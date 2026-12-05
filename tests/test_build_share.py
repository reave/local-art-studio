import io
import json
import sys
import zipfile
from pathlib import Path

import pytest
from PIL import Image, PngImagePlugin

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import build_share  # noqa: E402

# Synthetic strings only: the owner's real deny-list is never read or copied by tests.
SECRET = "Zorblax Quimby"
OTHER = "plumfeather"
R = build_share.REDACTED


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "leak-denylist.txt").write_text(f"# synthetic\n{OTHER}\n\n{SECRET}\n", encoding="utf-8")
    monkeypatch.setenv("LOCAL_ART_STUDIO_HOME", str(home))
    return home


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "share"
    root.mkdir()
    return root


def _scan(root):
    notes = []
    return build_share.leak_scan(root, notes), notes


def _no_matched_text(hits):
    blob = "\n".join(hits).lower()
    assert SECRET.lower() not in blob and OTHER not in blob


def test_clean_tree_passes(tree):
    (tree / "SKILL.md").write_text("# Nothing personal here\n", encoding="utf-8")
    (tree / "profile.example.json").write_text(json.dumps({"skill_dir": "<you>", "n": 3}), encoding="utf-8")
    Image.new("RGB", (4, 4)).save(tree / "ok.png")
    hits, notes = _scan(tree)
    assert hits == [] and notes == []


def test_content_hit_reports_path_channel_and_number_only(tree):
    (tree / "a").mkdir()
    (tree / "a" / "doc.md").write_text(f"made by {SECRET.upper()}\n", encoding="utf-8")
    hits, _ = _scan(tree)
    assert hits == ["a/doc.md: content: deny-listed string #2"]
    _no_matched_text(hits)


def test_builtin_patterns_report_without_matched_text(tree):
    (tree / "x.txt").write_text("see C:\\Users\\someone\\x on an RTX card", encoding="utf-8")
    hits, _ = _scan(tree)
    assert sorted(hits) == sorted([
        "x.txt: content: GPU model name",
        "x.txt: content: personal Windows home folder",
    ])


def test_file_and_folder_names(tree):
    d = tree / f"{OTHER}-notes"
    d.mkdir()
    (d / f"{SECRET}.txt").write_text("fine", encoding="utf-8")
    hits, _ = _scan(tree)
    # A leaking name is redacted in the printed path, so the report never carries it.
    assert f"{R}: name: deny-listed string #1" in hits
    assert f"{R}/{R}: name: deny-listed string #2" in hits
    _no_matched_text(hits)


def test_png_text_chunks(tree):
    for kind, name in (("text", "t.png"), ("itxt", "i.png"), ("ztxt", "z.png")):
        meta = PngImagePlugin.PngInfo()
        if kind == "text":
            meta.add_text("Comment", f"by {SECRET}")
        elif kind == "itxt":
            meta.add_itxt("Author", f"by {SECRET}", lang="en", tkey="Author")
        else:
            meta.add_text("Description", f"by {SECRET}", zip=True)
        Image.new("RGB", (4, 4)).save(tree / name, pnginfo=meta)
    hits, notes = _scan(tree)
    for n in ("i.png", "t.png", "z.png"):
        assert f"{n}: png-text: deny-listed string #2" in hits
    assert notes == []
    _no_matched_text(hits)


def test_jpeg_exif_and_xmp(tree):
    img = Image.new("RGB", (8, 8))
    exif = Image.Exif()
    exif[0x013B] = f"{SECRET}"  # Artist
    img.save(tree / "e.jpg", exif=exif)
    xmp = b"http://ns.adobe.com/xap/1.0/\x00<x:xmpmeta><dc:creator>" + OTHER.encode() + b"</dc:creator></x:xmpmeta>"
    img.save(tree / "x.jpg", xmp=xmp)
    hits, _ = _scan(tree)
    assert "e.jpg: image-meta: deny-listed string #2" in hits
    assert "x.jpg: image-meta: deny-listed string #1" in hits
    _no_matched_text(hits)


def test_svg_as_text_including_entities(tree):
    (tree / "a.svg").write_text(f"<svg xmlns='http://www.w3.org/2000/svg'><title>{SECRET}</title></svg>", encoding="utf-8")
    ents = "".join(f"&#{ord(c)};" for c in OTHER)
    (tree / "b.svg").write_text(f"<svg xmlns='http://www.w3.org/2000/svg'><desc>{ents}</desc></svg>", encoding="utf-8")
    hits, _ = _scan(tree)
    assert "a.svg: svg: deny-listed string #2" in hits
    assert "b.svg: svg: deny-listed string #1" in hits


def test_json_values_recursively_catch_escaped_text(tree):
    # \u escapes hide the string from a raw text scan; only parsed values reveal it.
    escaped = "".join(f"\\u{ord(c):04x}" for c in SECRET)
    (tree / "p.json").write_text('{"a": [{"b": {"c": "' + escaped + '"}}]}', encoding="utf-8")
    hits, _ = _scan(tree)
    assert "p.json: json: deny-listed string #2" in hits


def test_zip_comment_entry_names_and_members(tmp_path, tree):
    z = tree / "bundle.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr(f"dir/{OTHER}.txt", "clean")
        zf.writestr("notes.md", f"by {SECRET}")
        zf.comment = SECRET.encode()
    hits, _ = _scan(tree)
    assert "bundle.zip: zip-comment: deny-listed string #2" in hits
    assert f"bundle.zip!dir/{R}: zip-entry-name: deny-listed string #1" in hits
    assert "bundle.zip!notes.md: content: deny-listed string #2" in hits
    _no_matched_text(hits)
    # Also when handed a zip directly.
    direct, _ = _scan(z)
    assert "bundle.zip: zip-comment: deny-listed string #2" in direct


def test_zip_entry_comment(tree):
    z = tree / "c.zip"
    with zipfile.ZipFile(z, "w") as zf:
        info = zipfile.ZipInfo("a.txt")
        info.comment = SECRET.encode()
        zf.writestr(info, "x")
    hits, _ = _scan(tree)
    assert hits == ["c.zip!a.txt: zip-entry-comment: deny-listed string #2"]


def test_unparseable_binary_is_noted_not_skipped(tree):
    (tree / "blob.bin").write_bytes(b"\x00\x01\x02 no parser for this \xff\xfe")
    (tree / "bad.png").write_bytes(b"not really a png")
    hits, notes = _scan(tree)
    assert hits == []
    assert any(n.startswith("blob.bin: not scanned") for n in notes)
    assert any(n.startswith("bad.png: not scanned") for n in notes)


def test_binary_blob_still_gets_a_byte_level_denylist_look(tree):
    (tree / "blob.bin").write_bytes(b"\x00\x00" + SECRET.encode("utf-16-le") + b"\x00")
    hits, notes = _scan(tree)
    assert hits == ["blob.bin: binary-bytes: deny-listed string #2"]
    assert notes


def test_missing_denylist_is_noted(tree, monkeypatch, tmp_path):
    empty = tmp_path / "nohome"
    empty.mkdir()
    monkeypatch.setenv("LOCAL_ART_STUDIO_HOME", str(empty))
    (tree / "a.md").write_text("hello", encoding="utf-8")
    hits, notes = _scan(tree)
    assert hits == [] and any("no usable deny-list" in n for n in notes)


def test_main_exit_codes(tree, capsys):
    (tree / "a.md").write_text("hello", encoding="utf-8")
    assert build_share.main([str(tree)]) == 0
    (tree / "b.md").write_text(SECRET, encoding="utf-8")
    assert build_share.main([str(tree)]) == 1
    out = capsys.readouterr().out
    assert "b.md: content: deny-listed string #2" in out and SECRET not in out


# ---- fix round 1 ----
import gzip  # noqa: E402
import struct  # noqa: E402
import zlib  # noqa: E402


def _zip_bytes(name, payload=b"hello world", comment=b"", compression=zipfile.ZIP_STORED):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression) as zf:
        zf.writestr(name, payload)
        zf.comment = comment
    return buf.getvalue()


def _patch(raw, sig, offset, new):
    out = bytearray(raw)
    i = 0
    while (i := raw.find(sig, i)) != -1:
        out[i + offset:i + offset + len(new)] = new
        i += 4
    return bytes(out)


def test_zip_bad_crc_is_a_note_and_the_scan_continues(tree):
    raw = _zip_bytes(f"{SECRET}.txt", b"payload-bytes")
    raw = raw.replace(b"payload-bytes", b"paYload-bytes")
    (tree / "bad.zip").write_bytes(raw)
    (tree / "later.md").write_text(SECRET, encoding="utf-8")
    hits, notes = _scan(tree)
    assert "later.md: content: deny-listed string #2" in hits
    assert f"bad.zip!{R}: zip-entry-name: deny-listed string #2" in hits
    assert any("BadZipFile" in n for n in notes)
    _no_matched_text(hits + notes)


def test_zip_encrypted_and_unsupported_compression_are_notes(tree):
    enc = _patch(_zip_bytes("a.txt"), b"PK\x03\x04", 6, b"\x01\x00")
    enc = _patch(enc, b"PK\x01\x02", 8, b"\x01\x00")
    (tree / "enc.zip").write_bytes(enc)
    odd = _patch(_zip_bytes(f"{OTHER}.txt"), b"PK\x03\x04", 8, struct.pack("<H", 99))
    odd = _patch(odd, b"PK\x01\x02", 10, struct.pack("<H", 99))
    (tree / "odd.zip").write_bytes(odd)
    hits, notes = _scan(tree)
    assert any(n.startswith("enc.zip!a.txt") for n in notes)
    assert any(n.startswith("odd.zip!") and "NotImplementedError" in n for n in notes)
    _no_matched_text(hits + notes)


def test_nesting_is_limited_for_every_archive_kind(tree):
    blob = b"clean"
    for _ in range(6):
        blob = _zip_bytes("inner.bin", blob)  # nested zips named without a .zip suffix
    (tree / "deep.dat").write_bytes(blob)
    g = SECRET.encode()
    for _ in range(6):
        g = gzip.compress(g)
    (tree / "deepgz.dat").write_bytes(g)
    hits, notes = _scan(tree)
    assert sum("nested too deep" in n for n in notes) == 2


def test_missing_and_empty_root_are_bad_input(tmp_path, capsys):
    assert build_share.main([str(tmp_path / "nope")]) == 2
    empty = tmp_path / "empty"
    (empty / "sub").mkdir(parents=True)
    assert build_share.main([str(empty)]) == 2
    badzip = tmp_path / "b.zip"
    badzip.write_bytes(b"PK\x03\x04 not a zip")
    assert build_share.main([str(badzip)]) == 2
    with pytest.raises(build_share.ScanInputError):
        build_share.leak_scan(tmp_path / "nope")


def test_cli_crash_has_no_traceback(tree, monkeypatch, capsys):
    (tree / "a.md").write_text("x", encoding="utf-8")

    def boom(*a, **k):
        raise ValueError(f"secret {SECRET}")

    monkeypatch.setattr(build_share, "leak_scan", boom)
    assert build_share.main([str(tree)]) == 3
    out = capsys.readouterr()
    assert "scan crashed: ValueError" in out.err
    assert "Traceback" not in out.err + out.out and SECRET not in out.err + out.out


def _png_with_chunk(extra_chunk=b"", trailing=b""):
    buf = io.BytesIO()
    Image.new("RGB", (4, 4)).save(buf, "PNG")
    raw = buf.getvalue()
    iend = raw.rindex(b"\x00\x00\x00\x00IEND")
    return raw[:iend] + extra_chunk + raw[iend:] + trailing


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def test_images_get_a_byte_level_pass(tree):
    (tree / "private.png").write_bytes(_png_with_chunk(_chunk(b"prVt", SECRET.encode())))
    (tree / "after.png").write_bytes(_png_with_chunk(trailing=b"junk" + SECRET.encode()))
    buf = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buf, "JPEG")
    (tree / "after.jpg").write_bytes(buf.getvalue() + SECRET.encode())
    (tree / "broken.png").write_bytes(b"\x89PNG\r\n\x1a\n" + SECRET.encode())
    hits, notes = _scan(tree)
    for n in ("private.png", "after.png", "after.jpg", "broken.png"):
        assert f"{n}: binary-bytes: deny-listed string #2" in hits, n
    assert any(n.startswith("broken.png") and "image unreadable" in n for n in notes)
    _no_matched_text(hits + notes)


def test_utf16_xmp_and_big_endian_exif_usercomment(tree):
    img = Image.new("RGB", (8, 8))
    xmp = b"http://ns.adobe.com/xap/1.0/\x00" + f"<x>{SECRET}</x>".encode("utf-16-le")
    img.save(tree / "x16.jpg", xmp=xmp)
    exif = Image.Exif()
    exif.get_ifd(0x8769)[0x9286] = b"UNICODE\x00" + SECRET.encode("utf-16-be")
    img.save(tree / "be.jpg", exif=exif)
    hits, _ = _scan(tree)
    assert any(h.startswith("x16.jpg:") for h in hits)
    assert any(h.startswith("be.jpg:") for h in hits)
    assert SECRET in build_share._decodings(SECRET.encode("utf-16-be"))


def test_utf16_without_bom_and_zip_comment(tree):
    (tree / "le.txt").write_bytes(SECRET.encode("utf-16-le"))
    (tree / "be.txt").write_bytes(SECRET.encode("utf-16-be"))
    (tree / "odd.txt").write_bytes(b"x" + SECRET.encode("utf-16-le"))
    (tree / "c.zip").write_bytes(_zip_bytes("a.txt", comment=SECRET.encode("utf-16-le")))
    hits, notes = _scan(tree)
    for n in ("le.txt", "be.txt", "odd.txt"):
        assert f"{n}: content: deny-listed string #2" in hits, n
    assert "c.zip: zip-comment: deny-listed string #2" in hits


def test_builtin_patterns_do_not_fire_on_random_binary(tree):
    (tree / "r.bin").write_bytes(b"\x00D:/\x00 3090 " + bytes(range(256)))
    hits, notes = _scan(tree)
    assert hits == [] and notes


def test_split_deny_listed_string_is_caught(tree):
    a, b = SECRET.split(" ")
    (tree / "a.md").write_text(f"{a}\n{b}", encoding="utf-8")
    (tree / "b.md").write_text(f"**{a}**\u00a0 {b}", encoding="utf-8")
    (tree / "c.md").write_text(f"{a}   _{b}_", encoding="utf-8")
    hits, _ = _scan(tree)
    assert sorted(hits) == [f"{n}.md: content: deny-listed string #2" for n in "abc"]


def test_u_escapes_in_any_text_file_and_gzip(tree):
    escaped = "".join(f"\\u{ord(c):04x}" for c in SECRET)
    (tree / "p.jsonl").write_text('{"k": "' + escaped + '"}', encoding="utf-8")
    (tree / "t.svgz").write_bytes(gzip.compress(f"<svg><title>{SECRET}</title></svg>".encode()))
    (tree / "t.gz").write_bytes(gzip.compress(SECRET.encode()))
    hits, _ = _scan(tree)
    assert "p.jsonl: content: deny-listed string #2" in hits
    assert "t.svgz!(gunzip): svg: deny-listed string #2" in hits
    assert "t.gz!(gunzip): content: deny-listed string #2" in hits


def test_png_itxt_language_tag(tree):
    meta = PngImagePlugin.PngInfo()
    meta.add_itxt("k", "v", lang=OTHER, tkey="k")
    Image.new("RGB", (4, 4)).save(tree / "l.png", pnginfo=meta)
    hits, _ = _scan(tree)
    assert any(h.startswith("l.png:") and "deny-listed string #1" in h for h in hits)


def test_require_denylist(tree, _home):
    (tree / "a.md").write_text("hello", encoding="utf-8")
    assert build_share.main([str(tree), "--require-denylist"]) == 0
    (_home / "leak-denylist.txt").write_text("# only a comment\n\n", encoding="utf-8")
    assert build_share.main([str(tree), "--require-denylist"]) == 2
    assert build_share.main([str(tree)]) == 0
    (_home / "leak-denylist.txt").unlink()
    assert build_share.main([str(tree), "--require-denylist"]) == 2


def test_exclude_globs(tree):
    (tree / "__pycache__").mkdir()
    (tree / "__pycache__" / "m.cpython-312.pyc").write_bytes(b"\x00" + SECRET.encode())
    (tree / "x.pyc").write_bytes(SECRET.encode())
    (tree / "keep.md").write_text("fine", encoding="utf-8")
    assert build_share.leak_scan(tree) != []
    notes = []
    assert build_share.leak_scan(tree, notes, exclude_globs=["__pycache__", "*.pyc"]) == []
    assert notes == []
    assert build_share.main([str(tree), "--exclude", "__pycache__", "--exclude", "*.pyc"]) == 0


# ---- fix round 2 ----
def test_nul_prefixed_binaries_still_get_the_byte_pass(tree):
    (tree / "a.ico").write_bytes(b"\x00\x00\x01\x00" + SECRET.encode())
    (tree / "m.pyc").write_bytes(b"\x00" + SECRET.encode())
    hits, _ = _scan(tree)
    assert "a.ico: binary-bytes: deny-listed string #2" in hits
    assert "m.pyc: binary-bytes: deny-listed string #2" in hits


def test_leaking_empty_folder_name_is_a_hit_else_no_files_is_bad_input(tmp_path):
    bad = tmp_path / "bad"
    (bad / OTHER).mkdir(parents=True)
    assert build_share.leak_scan(bad) == [f"{R}: name: deny-listed string #1"]
    assert build_share.main([str(bad)]) == 1
    ok = tmp_path / "ok"
    (ok / "sub").mkdir(parents=True)
    assert build_share.main([str(ok)]) == 2


def test_one_hit_per_path_and_pattern(tree):
    meta = PngImagePlugin.PngInfo()
    meta.add_text("Comment", SECRET)
    Image.new("RGB", (4, 4)).save(tree / "t.png", pnginfo=meta)
    hits, _ = _scan(tree)
    assert hits == ["t.png: png-text: deny-listed string #2"]


def test_exclude_reports_the_count_on_stderr(tree, capsys):
    (tree / "d").mkdir()
    (tree / "d" / "a.txt").write_text("x", encoding="utf-8")
    (tree / "d" / "b.txt").write_text("x", encoding="utf-8")
    (tree / "keep.md").write_text("x", encoding="utf-8")
    assert build_share.main([str(tree), "--exclude", "d"]) == 0
    assert "excluded 2 file(s)" in capsys.readouterr().err
