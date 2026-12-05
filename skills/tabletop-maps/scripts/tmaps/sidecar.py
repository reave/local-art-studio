"""The user-STL source marker (rule 7.6): files made from a seller's STL (Hero Forge and similar) are never AI input.

A render of such an STL carries two marks:

* ``<file>.source.json`` next to it, with ``"source": "user-stl"`` (written by ``write_user_stl_sidecar``);
* a PNG ``tEXt`` chunk ``local-art-studio:source`` = ``user-stl`` inside the image, so a plain copy or a rename
  that leaves the ``.source.json`` behind is still caught.

Every command that sends an image to local-ai-art calls ``refuse_if_user_stl`` first. ``is_user_stl`` is the check:

* an ``.stl`` file;
* a file (or, for a symlink, its resolved target) with a ``.source.json`` that says ``user-stl``, or that exists
  but cannot be read (fail safe);
* a PNG carrying the text marker;
* a hard link to a tagged file in the same folder (same device and file id as a file that has a ``.source.json``).

Limits, said plainly: an image editor that re-saves the PNG can drop the text chunk, a screenshot or a copy through
the clipboard has neither mark, and a hard link in *another* folder to a file that is not a PNG is not found. The
marks catch accidents; the rule still depends on the user keeping such renders out of AI steps.
"""
from __future__ import annotations

import json
import os
import struct
import sys
import zlib
from pathlib import Path

from . import artcommon

SOURCE = "user-stl"
PNG_KEY = "local-art-studio:source"
REFUSAL = "this file comes from a miniature you own; it is never sent to AI tools (the seller's terms)"
_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_TEXT_CHUNKS = (b"tEXt", b"zTXt", b"iTXt")
_MAX_TEXT_CHUNK = 1 << 20   # a text chunk bigger than this is not ours; skip it


def sidecar_path(path) -> Path:
    path = Path(path)
    return path.with_name(path.name + ".source.json")


def sidecar_bytes(stl_name) -> bytes:
    """The ``.source.json`` content for a render of ``stl_name`` (only the file's base name is recorded)."""
    data = {"ai": False, "source": SOURCE, "file": Path(str(stl_name)).name}
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def write_user_stl_sidecar(png, stl_name) -> Path:
    """Write ``<png>.source.json`` atomically and return its path."""
    side = sidecar_path(png)
    artcommon.write_bytes_atomic(side, sidecar_bytes(stl_name))
    return side


def png_info():
    """A PIL ``PngInfo`` carrying the text marker, for ``Image.save(..., pnginfo=...)``."""
    from PIL.PngImagePlugin import PngInfo

    info = PngInfo()
    info.add_text(PNG_KEY, SOURCE)
    return info


def _text_of(kind: bytes, data: bytes):
    """(keyword, text) of a tEXt, zTXt or iTXt chunk body; None when it cannot be read."""
    try:
        key, _, rest = data.partition(b"\0")
        if kind == b"tEXt":
            return key.decode("latin-1"), rest.decode("latin-1")
        if kind == b"zTXt":
            return key.decode("latin-1"), zlib.decompress(rest[1:]).decode("latin-1")
        flag, rest = rest[0], rest[2:]                       # iTXt: flag, method, language, translated key, text
        _, _, rest = rest.partition(b"\0")
        _, _, text = rest.partition(b"\0")
        if flag:
            text = zlib.decompress(text)
        return key.decode("latin-1"), text.decode("utf-8", "replace")
    except (ValueError, zlib.error, IndexError):
        return None


def png_has_marker(path) -> bool:
    """True when the PNG at ``path`` has the user-STL text chunk anywhere in it (the whole chunk list is walked, so
    a chunk another tool put after the image data is found too). Not a PNG, or unreadable: False."""
    try:
        with open(path, "rb") as f:
            if f.read(8) != _PNG_SIG:
                return False
            while True:
                head = f.read(8)
                if len(head) < 8:
                    return False
                length, kind = struct.unpack(">I4s", head)
                if kind in _TEXT_CHUNKS and length <= _MAX_TEXT_CHUNK:
                    found = _text_of(kind, f.read(length))
                    f.seek(4, os.SEEK_CUR)                    # the CRC
                    if found and found[0] == PNG_KEY and found[1].strip().lower() == SOURCE:
                        return True
                else:
                    f.seek(length + 4, os.SEEK_CUR)
                if kind == b"IEND":
                    return False
    except OSError:
        return False


def _sidecar_says_user_stl(path: Path) -> bool:
    side = sidecar_path(path)
    if not side.is_file():
        return False
    try:
        data = json.loads(side.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return True                                           # unreadable: fail safe
    if not isinstance(data, dict):
        return True
    source = data.get("source")
    if isinstance(source, str) and source.strip().lower() == SOURCE:
        return True
    return data.get("ai") is False   # {"ai": false} means keep away from AI steps, whatever "source" says


def _hardlink_of_tagged(path: Path) -> bool:
    """A name for the same file (same device and file id) as one that has a user-STL ``.source.json`` beside it.
    Only looked for when the file has more than one name, and only in its own folder."""
    try:
        st = path.stat()
        if st.st_nlink < 2 or not st.st_ino:
            return False
        for side in path.parent.glob("*.source.json"):
            other = side.with_name(side.name[:-len(".source.json")])
            if other == path or not other.is_file():
                continue
            ost = other.stat()
            if (ost.st_ino, ost.st_dev) == (st.st_ino, st.st_dev) and _sidecar_says_user_stl(other):
                return True
    except OSError:
        return False
    return False


def is_user_stl(path) -> bool:
    """True when ``path`` is an STL, carries the user-STL marks (see the module notes), or is a link to a file that
    does. A mark that cannot be read counts as user-stl, to fail safe."""
    path = Path(path)
    candidates = [path]
    try:
        resolved = path.resolve()
        if resolved != path:
            candidates.append(resolved)                       # a symlink or junction: judge the target too
    except (OSError, RuntimeError):
        pass
    for p in candidates:
        if p.suffix.lower() == ".stl":
            return True
        if _sidecar_says_user_stl(p) or png_has_marker(p) or _hardlink_of_tagged(p):
            return True
    return False


def refuse_if_user_stl(path) -> bool:
    """True after printing the refusal when ``path`` is a user-STL file. Callers return exit 1 and call no engine."""
    if path is not None and is_user_stl(path):
        print(REFUSAL, file=sys.stderr)
        return True
    return False
