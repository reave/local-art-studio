"""The user-STL source marks: the .source.json file, the PNG text chunk, links, and the refusal message."""
import json
import os
import shutil
import struct
import zlib
from pathlib import Path

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from tmaps import sidecar

MESSAGE = "this file comes from a miniature you own; it is never sent to AI tools (the seller's terms)"


def plain_png(path, size=(8, 8)):
    Image.new("RGBA", size, (10, 20, 30, 255)).save(path)
    return Path(path)


def marked_png(path):
    Image.new("RGBA", (8, 8), (10, 20, 30, 255)).save(path, pnginfo=sidecar.png_info())
    return Path(path)


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def png_with_chunk_after_idat(path, kind, body):
    """A plain PNG with an extra chunk between its image data and IEND (where a tool may put text)."""
    raw = plain_png(path).read_bytes()
    iend = raw.rindex(b"\x00\x00\x00\x00IEND")
    Path(path).write_bytes(raw[:iend] + chunk(kind, body) + raw[iend:])
    return Path(path)


def test_writer_writes_the_record_atomically(tmp_path):
    png = plain_png(tmp_path / "tok.png")
    side = sidecar.write_user_stl_sidecar(png, r"C:\somewhere\Hero Mini.stl")
    assert side == tmp_path / "tok.png.source.json"
    assert json.loads(side.read_text(encoding="utf-8")) == {"ai": False, "source": "user-stl", "file": "Hero Mini.stl"}
    assert sorted(p.name for p in tmp_path.iterdir()) == ["tok.png", "tok.png.source.json"]   # no temp file left
    assert sidecar.is_user_stl(png) is True


def test_writer_replaces_an_existing_record(tmp_path):
    png = plain_png(tmp_path / "tok.png")
    (tmp_path / "tok.png.source.json").write_text("{old", encoding="utf-8")
    sidecar.write_user_stl_sidecar(png, "a.stl")
    assert json.loads((tmp_path / "tok.png.source.json").read_text(encoding="utf-8"))["file"] == "a.stl"


def test_stl_files_and_malformed_records_count(tmp_path):
    assert sidecar.is_user_stl(tmp_path / "x.STL") is True
    png = plain_png(tmp_path / "a.png")
    assert sidecar.is_user_stl(png) is False
    side = tmp_path / "a.png.source.json"
    side.write_text(json.dumps({"source": "image3d"}), encoding="utf-8")
    assert sidecar.is_user_stl(png) is False
    side.write_text("{oops", encoding="utf-8")
    assert sidecar.is_user_stl(png) is True
    side.write_text("[]", encoding="utf-8")
    assert sidecar.is_user_stl(png) is True


def test_a_missing_file_is_not_user_stl(tmp_path):
    assert sidecar.is_user_stl(tmp_path / "nothing.png") is False


# ---- the PNG text chunk -------------------------------------------------------------------------------

def test_png_marker_is_found_without_any_record(tmp_path):
    assert sidecar.is_user_stl(marked_png(tmp_path / "m.png")) is True
    assert not (tmp_path / "m.png.source.json").exists()


def test_a_plain_copy_of_a_marked_png_is_still_caught(tmp_path):
    src = marked_png(tmp_path / "m.png")
    sidecar.write_user_stl_sidecar(src, "h.stl")
    other = tmp_path / "elsewhere"
    other.mkdir()
    shutil.copyfile(src, other / "renamed.png")             # the .source.json stays behind
    assert not (other / "renamed.png.source.json").exists()
    assert sidecar.is_user_stl(other / "renamed.png") is True


def test_a_resave_that_drops_the_chunk_is_not_caught_the_documented_limit(tmp_path):
    src = marked_png(tmp_path / "m.png")
    with Image.open(src) as im:
        im.save(tmp_path / "resaved.png")                     # an editor that writes no text chunks
    assert sidecar.is_user_stl(tmp_path / "resaved.png") is False


def test_other_text_chunks_and_values_do_not_count(tmp_path):
    other = tmp_path / "o.png"
    info = PngInfo()
    info.add_text("Comment", "user-stl")
    info.add_text(sidecar.PNG_KEY, "something-else")
    Image.new("RGB", (4, 4)).save(other, pnginfo=info)
    assert sidecar.is_user_stl(other) is False


def test_the_marker_is_found_in_every_text_chunk_kind_and_after_the_image_data(tmp_path):
    key = sidecar.PNG_KEY.encode("latin-1")
    value = sidecar.SOURCE.encode("latin-1")
    t = png_with_chunk_after_idat(tmp_path / "t.png", b"tEXt", key + b"\0" + value)
    z = png_with_chunk_after_idat(tmp_path / "z.png", b"zTXt", key + b"\0\0" + zlib.compress(value))
    i = png_with_chunk_after_idat(tmp_path / "i.png", b"iTXt", key + b"\0\0\0\0\0" + value)
    ic = png_with_chunk_after_idat(tmp_path / "ic.png", b"iTXt", key + b"\0\1\0\0\0" + zlib.compress(value))
    for p in (t, z, i, ic):
        assert sidecar.png_has_marker(p) is True, p.name
        assert sidecar.is_user_stl(p) is True


def test_pillow_itxt_and_ztxt_markers(tmp_path):
    for zip_ in (False, True):
        p = tmp_path / f"p{zip_}.png"
        info = PngInfo()
        info.add_text(sidecar.PNG_KEY, sidecar.SOURCE, zip=zip_)
        Image.new("RGB", (4, 4)).save(p, pnginfo=info)
        assert sidecar.png_has_marker(p) is True
    p = tmp_path / "itxt.png"
    info = PngInfo()
    info.add_itxt(sidecar.PNG_KEY, sidecar.SOURCE)
    Image.new("RGB", (4, 4)).save(p, pnginfo=info)
    assert sidecar.png_has_marker(p) is True


def test_a_damaged_or_foreign_file_is_not_a_marker_hit(tmp_path):
    good = marked_png(tmp_path / "g.png").read_bytes()
    (tmp_path / "cut.png").write_bytes(good[:20])
    (tmp_path / "junk.png").write_bytes(b"not a png at all")
    (tmp_path / "a.jpg").write_bytes(b"\xff\xd8\xff\xe0 not really")
    for name in ("cut.png", "junk.png", "a.jpg"):
        assert sidecar.is_user_stl(tmp_path / name) is False


# ---- links -------------------------------------------------------------------------------------------

def test_a_symlink_to_a_tagged_file_is_caught(tmp_path):
    (tmp_path / "real").mkdir()
    target = plain_png(tmp_path / "real" / "tok.png")
    sidecar.write_user_stl_sidecar(target, "h.stl")
    link = tmp_path / "link.png"
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        pytest.skip("this account cannot create symlinks")
    assert not (tmp_path / "link.png.source.json").exists()
    assert sidecar.is_user_stl(link) is True


def test_a_hardlink_in_the_same_folder_to_a_tagged_file_is_caught(tmp_path):
    tagged = plain_png(tmp_path / "tok.png")
    sidecar.write_user_stl_sidecar(tagged, "h.stl")
    alias = tmp_path / "alias.png"
    try:
        os.link(tagged, alias)
    except OSError:
        pytest.skip("hard links are not available here")
    assert sidecar.is_user_stl(alias) is True


def test_a_hardlink_to_an_untagged_file_is_not_flagged(tmp_path):
    a = plain_png(tmp_path / "a.png")
    other = plain_png(tmp_path / "other.png")
    sidecar.write_user_stl_sidecar(other, "h.stl")
    b = tmp_path / "b.png"
    try:
        os.link(a, b)
    except OSError:
        pytest.skip("hard links are not available here")
    assert sidecar.is_user_stl(b) is False


def test_a_hardlink_in_another_folder_is_only_caught_by_the_png_marker(tmp_path):
    (tmp_path / "x").mkdir()
    (tmp_path / "y").mkdir()
    plain = plain_png(tmp_path / "x" / "plain.png")
    sidecar.write_user_stl_sidecar(plain, "h.stl")
    marked = marked_png(tmp_path / "x" / "marked.png")
    try:
        os.link(plain, tmp_path / "y" / "plain2.png")
        os.link(marked, tmp_path / "y" / "marked2.png")
    except OSError:
        pytest.skip("hard links are not available here")
    assert sidecar.is_user_stl(tmp_path / "y" / "plain2.png") is False      # the documented limit
    assert sidecar.is_user_stl(tmp_path / "y" / "marked2.png") is True


# ---- the refusal -------------------------------------------------------------------------------------

def test_refuse_prints_exactly_the_message(tmp_path, capsys):
    assert sidecar.REFUSAL == MESSAGE
    assert sidecar.refuse_if_user_stl(tmp_path / "hero.stl") is True
    assert capsys.readouterr().err == MESSAGE + "\n"
    assert sidecar.refuse_if_user_stl(plain_png(tmp_path / "ok.png")) is False
    assert sidecar.refuse_if_user_stl(None) is False
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("data", [{"source": "USER-STL"}, {"source": " User-Stl "},
                                  {"ai": False, "source": "hero forge"}, {"ai": False}])
def test_the_sidecar_match_ignores_case_and_honours_ai_false(tmp_path, data):
    png = plain_png(tmp_path / "pic.png")
    sidecar.sidecar_path(png).write_text(json.dumps(data), encoding="utf-8")
    assert sidecar.is_user_stl(png) is True


def test_a_sidecar_that_allows_ai_does_not_refuse(tmp_path):
    png = plain_png(tmp_path / "pic.png")
    sidecar.sidecar_path(png).write_text(json.dumps({"ai": True, "source": "my own painting"}), encoding="utf-8")
    assert sidecar.is_user_stl(png) is False
