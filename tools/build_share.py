"""Share-package build: the leak scan, and the build that copies the whitelist into a folder and zip.

leak_scan(root) walks a folder (or one zip) and reports every owner-specific leak as
"<path>: <channel>: <pattern id>". A hit never contains the matched text; a deny-list
hit reads "deny-listed string #N". Binary files the scan cannot parse are noted, never
silently skipped. Any per-file failure becomes a note naming only the exception type
(never its message, which can carry a leaking file name) and the scan goes on.

Channels: content, name, svg, json, png-text, image-meta, binary-bytes, zip-comment,
zip-entry-name, zip-entry-comment. Zip members and gunzipped files are scanned with the
same rules, as "<archive>!<entry>".

Exit codes of the CLI: 0 clean, 1 hits found, 2 bad input, 3 internal crash.

Build: `build_share.py [build] --out DIR [--package friend|full] [--claude-ai] [--zip | --no-zip] [--allow-dirty]` copies the HEAD versions of the tracked files named by
tools/share-manifest.json into DIR, writes plugin.json, marketplace.json and VERSION, leak-scans
the folder and the zip (deny-list required), runs `claude plugin validate` when `claude` is on PATH
and writes a deterministic local-art-studio-<version>.zip (local-art-studio-full-<version>.zip for the
`full` package) next to DIR. `--claude-ai` also writes claude-ai/<skill>.zip next to DIR, one per skill of the
package, for the claude.ai skill upload; it also removes this tool's own earlier zips there for skills the
package does not have. Exit codes: 0 built, 1 leak
(output deleted), 2 bad input or no deny-list, 3 crash, 4 `claude plugin validate` failed.
"""
import argparse
import fnmatch
import hashlib
import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import leakpatterns  # noqa: E402

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".tif", ".tiff", ".bmp"}
ZIP_SUFFIXES = {".zip"}
GZIP_SUFFIXES = {".gz", ".svgz"}
MAX_ARCHIVE_ENTRY = 64 * 1024 * 1024
MAX_ARCHIVE_DEPTH = 3
REDACTED = "[name redacted]"
WINDOW = 4 * 1024 * 1024

EXIT_CLEAN, EXIT_HITS, EXIT_BAD_INPUT, EXIT_CRASH = 0, 1, 2, 3


class ScanInputError(Exception):
    """The scan could not run on the given input (missing/empty root, bad zip root, no deny-list)."""


_EMPHASIS = re.compile("[*_`~​‍﻿]")
_SPACE = re.compile(r"\s+")
_U_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})")


def _collapse(text):
    """Text with Markdown emphasis removed and every whitespace run (nbsp, line breaks) made one space."""
    return _SPACE.sub(" ", _EMPHASIS.sub("", text))


def _unescape_u(text):
    """`text` with \\uXXXX escapes decoded, or None when it has none."""
    if "\\u" not in text:
        return None
    out = _U_ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), text)
    return out.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


class _Scan:
    def __init__(self, deny, notes):
        self.deny = deny
        self._deny_lower = [s.lower() for s in deny]
        self._deny_collapsed = [_collapse(s).lower() for s in deny]
        self.notes = notes
        self.hits = []
        self._seen = set()

    def labels(self, text, deny_only=False):
        found = [] if deny_only else leakpatterns.text_leaks(text, [], detail=False)
        if not self.deny:
            return found
        lowered = text.lower()
        collapsed = None
        for i, (plain, flat) in enumerate(zip(self._deny_lower, self._deny_collapsed)):
            if plain in lowered:
                found.append(f"deny-listed string #{i + 1}")
                continue
            if collapsed is None:  # a string split by a line break, nbsp or Markdown emphasis
                collapsed = _collapse(text).lower()
            if flat in collapsed:
                found.append(f"deny-listed string #{i + 1}")
        return found

    def shown(self, path):
        """The path as printed: a folder or file name that itself leaks is replaced, so a report never carries it."""
        parts = []
        for outer in path.split("!"):
            parts.append("/".join(REDACTED if self.labels(c) else c for c in outer.split("/")))
        return "!".join(parts)

    def text(self, path, channel, text, deny_only=False):
        path = self.shown(path)
        for label in self.labels(text, deny_only):
            key = (path, label)  # one hit per file and pattern, whichever channel found it first
            if key not in self._seen:
                self._seen.add(key)
                self.hits.append(f"{path}: {channel}: {label}")

    def note(self, path, why):
        self.notes.append(f"{self.shown(path)}: not scanned ({why})")


def _decodings(value):
    """Every plausible text reading of a metadata value (str, bytes, UTF-16 either way)."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
        return [raw.decode("utf-8", "replace"), raw.decode("latin-1"),
                raw.decode("utf-16-le", "replace"), raw.decode("utf-16-be", "replace")]
    return [str(value)]


def _walk_values(value, out):
    """Collect every string (and bytes) value of a nested dict/list/tuple, keys included."""
    if isinstance(value, dict):
        for k, v in value.items():
            _walk_values(k, out)
            _walk_values(v, out)
    elif isinstance(value, (list, tuple)):
        for v in value:
            _walk_values(v, out)
    elif isinstance(value, (str, bytes, bytearray)):
        out.append(value)
        for attr in ("lang", "tkey"):  # PNG iTXt language tag and keyword
            extra = getattr(value, attr, None)
            if isinstance(extra, str):
                out.append(extra)
    elif value is not None and not isinstance(value, (bool, int, float)):
        out.append(str(value))


def _byte_pass(scan, path, data):
    """Deny-list look at raw bytes (UTF-8, Latin-1, UTF-16 either way at either offset), in windows.

    Deny-list only: built-in patterns over compressed or random bytes would give false hits.
    """
    if not scan.deny:
        return
    for start in range(0, len(data), WINDOW):
        chunk = data[start:start + WINDOW + 512]
        scan.text(path, "binary-bytes", chunk.decode("utf-8", "replace"), deny_only=True)
        scan.text(path, "binary-bytes", chunk.decode("latin-1"), deny_only=True)
        for off in (0, 1):
            sub = chunk[off:]
            sub = sub[: len(sub) // 2 * 2]
            for enc in ("utf-16-le", "utf-16-be"):
                scan.text(path, "binary-bytes", sub.decode(enc, "replace"), deny_only=True)


def _scan_image(scan, path, data):
    try:
        from PIL import Image   # inside the try: without Pillow the raw-byte pass below must still run

        with Image.open(io.BytesIO(data)) as img:
            fmt = img.format
            img.load()  # PNG text chunks after the pixel data only appear once the file is read
            info = dict(img.info)
            texts = dict(getattr(img, "text", None) or {})
            exif = img.getexif()
            exif_values = []
            _walk_values(dict(exif), exif_values)
            for ifd_id in (0x8769, 0x8825, 0xA005):  # Exif, GPS, Interop sub-IFDs
                try:
                    _walk_values(dict(exif.get_ifd(ifd_id)), exif_values)
                except Exception:
                    pass
        values = []
        _walk_values(info, values)
        _walk_values(texts, values)
        channel = "png-text" if fmt == "PNG" else "image-meta"
        for value in values:
            for text in _decodings(value):
                scan.text(path, channel, text)
                scan.text(path, channel, html.unescape(text))
        for value in exif_values:
            for text in _decodings(value):
                scan.text(path, "image-meta", text)
    except Exception as exc:  # corrupt or unsupported image, or no Pillow: say so, do not skip silently
        scan.note(path, f"image unreadable: {type(exc).__name__}")
    _byte_pass(scan, path, data)  # private chunks, trailing data, UTF-16 XMP, anything the parsers skip


def _scan_json(scan, path, text):
    try:
        data = json.loads(text)
    except ValueError:
        return  # still scanned as plain text by the caller
    values = []
    _walk_values(data, values)
    for value in values:
        scan.text(path, "json", value if isinstance(value, str) else str(value))


def _scan_zip(scan, path, data, depth):
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except Exception as exc:
        scan.note(path, f"zip unreadable: {type(exc).__name__}")
        _byte_pass(scan, path, data)
        return
    with zf:
        for text in _decodings(zf.comment):
            scan.text(path, "zip-comment", text)
        for info in zf.infolist():
            entry = f"{path}!{info.filename}"
            scan.text(entry, "zip-entry-name", info.filename)
            for text in _decodings(info.comment) if info.comment else ():
                scan.text(entry, "zip-entry-comment", text)
            if info.is_dir():
                continue
            if info.flag_bits & 0x1:
                scan.note(entry, "zip entry encrypted")
                continue
            if info.file_size > MAX_ARCHIVE_ENTRY:
                scan.note(entry, "zip entry too large")
                continue
            try:
                member = zf.read(info)
            except Exception as exc:  # bad CRC, unsupported compression, truncated data
                scan.note(entry, f"zip entry unreadable: {type(exc).__name__}")
                continue
            _scan_blob(scan, entry, member, depth + 1)


def _scan_gzip(scan, path, data, depth, suffix):
    try:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        inner = d.decompress(data, MAX_ARCHIVE_ENTRY)
        if d.unconsumed_tail:
            scan.note(path, "gzip too large")
            return
    except Exception as exc:
        scan.note(path, f"gzip unreadable: {type(exc).__name__}")
        _byte_pass(scan, path, data)
        return
    inner_suffix = ".svg" if suffix == ".svgz" else Path(Path(path.split("!")[-1]).stem).suffix.lower()
    _scan_blob(scan, f"{path}!(gunzip)", inner, depth + 1, inner_suffix)


def _decode_text(data):
    """Readings of a file that is text, else None. UTF-16 is found with or without a BOM, either way, at
    either offset; every plausible reading is returned, since a misaligned one can look printable too."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return [data.decode("utf-16")]
        except UnicodeDecodeError:
            return None
    if b"\x00" not in data[:8192]:
        try:
            return [data.decode("utf-8-sig")]
        except UnicodeDecodeError:
            return None
    found = []
    for off in (0, 1):
        sub = data[off:]
        sub = sub[: len(sub) // 2 * 2]
        for enc in ("utf-16-le", "utf-16-be"):
            try:
                text = sub.decode(enc)
            except UnicodeDecodeError:
                continue
            head = text[:4096]
            if head and sum(c.isprintable() or c in "\r\n\t" for c in head) / len(head) > 0.95:
                found.append(text)
    return found or None


def _kind(data, suffix):
    if suffix in IMAGE_SUFFIXES or data[:8] == b"\x89PNG\r\n\x1a\n" or data[:3] == b"\xff\xd8\xff" \
            or data[:4] == b"GIF8" or (data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
        return "image"
    if suffix in ZIP_SUFFIXES or data[:4] in (b"PK\x03\x04", b"PK\x05\x06"):
        return "zip"
    if suffix in GZIP_SUFFIXES or data[:2] == b"\x1f\x8b":
        return "gzip"
    return "other"


def _scan_blob(scan, path, data, depth=0, suffix=None):
    try:
        _scan_blob_inner(scan, path, data, depth, suffix)
    except Exception as exc:  # one bad file never stops the scan or leaks its name via a message
        scan.note(path, f"scan failed: {type(exc).__name__}")


def _scan_blob_inner(scan, path, data, depth, suffix):
    if suffix is None:
        suffix = Path(path.split("!")[-1]).suffix.lower()
    kind = _kind(data, suffix)
    if kind == "image":
        _scan_image(scan, path, data)
        return
    if kind in ("zip", "gzip"):
        if depth >= MAX_ARCHIVE_DEPTH:
            scan.note(path, "archive nested too deep")
            return
        if kind == "zip":
            _scan_zip(scan, path, data, depth)
        else:
            _scan_gzip(scan, path, data, depth, suffix)
        return
    texts = _decode_text(data)
    if texts is None:
        scan.note(path, "binary, no parser")
        _byte_pass(scan, path, data)
        return
    channel = "svg" if suffix == ".svg" else "content"
    for text in texts:
        scan.text(path, channel, text)
        if suffix == ".svg":
            scan.text(path, channel, html.unescape(text))
        elif suffix == ".json":
            _scan_json(scan, path, text)
        unescaped = _unescape_u(text)
        if unescaped is not None:
            scan.text(path, channel, unescaped)
    if b"\x00" in data and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        # NULs without a BOM: a misaligned UTF-16 guess can look like text, so the raw bytes get a look too.
        _byte_pass(scan, path, data)


def _excluded(rel, globs):
    parts = rel.split("/")
    return any(fnmatch.fnmatch(part, g) for g in globs for part in parts) or any(fnmatch.fnmatch(rel, g) for g in globs)


def leak_scan(root, notes=None, exclude_globs=(), require_denylist=False, stats=None):
    """Leak hits under `root` (a folder, or one .zip file), as "<path>: <channel>: <pattern id>".

    Unparsed or unreadable files are appended to `notes` (a list) when one is given.
    `exclude_globs` (fnmatch patterns, matched against each path part and the relative path)
    skips folder entries such as "__pycache__" and "*.pyc".
    Raises ScanInputError for a missing or empty root, an unreadable zip root, or, with
    `require_denylist`, a missing or comment-only deny-list.
    """
    root = Path(root)
    notes = [] if notes is None else notes
    deny = leakpatterns.denylist()
    if not deny:
        if require_denylist:
            raise ScanInputError("deny-list missing or empty")
        notes.append("(deny-list): no usable deny-list found, personal-string check skipped")
    scan = _Scan(deny, notes)
    if root.is_file():
        if _kind(root.read_bytes()[:16], root.suffix.lower()) == "zip":
            try:
                with zipfile.ZipFile(root):
                    pass
            except Exception:
                raise ScanInputError("root zip unreadable") from None
        files = [(root, root.name)]
    elif root.is_dir():
        files = []
        for p in sorted(root.rglob("*")):
            rel = p.relative_to(root).as_posix()
            if exclude_globs and _excluded(rel, exclude_globs):
                if stats is not None and p.is_file():
                    stats["excluded"] = stats.get("excluded", 0) + 1
                continue
            scan.text(rel, "name", p.name)
            if p.is_file():
                files.append((p, rel))
        if not files and not scan.hits:  # a leaking empty-folder name is still a hit
            raise ScanInputError("root holds no files")
    else:
        raise ScanInputError("root does not exist")
    for p, rel in files:
        if root.is_file():
            scan.text(rel, "name", p.name)
        try:
            data = p.read_bytes()
        except OSError as exc:
            scan.note(rel, f"unreadable: {type(exc).__name__}")
            continue
        _scan_blob(scan, rel, data)
    return scan.hits


def scan_main(argv=None):
    parser = argparse.ArgumentParser(prog="build_share.py", description="Leak scan for a folder or zip.")
    parser.add_argument("root")
    parser.add_argument("--require-denylist", action="store_true")
    parser.add_argument("--exclude", action="append", default=[], metavar="GLOB")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    try:
        notes = []
        stats = {}
        hits = leak_scan(args.root, notes, exclude_globs=args.exclude, require_denylist=args.require_denylist,
                         stats=stats)
        if args.exclude:
            print(f"excluded {stats.get('excluded', 0)} file(s)", file=sys.stderr)
    except ScanInputError as exc:
        print(f"bad input: {exc}", file=sys.stderr)
        return EXIT_BAD_INPUT
    except Exception as exc:  # no traceback, which could carry a leaking name
        print(f"scan crashed: {type(exc).__name__}", file=sys.stderr)
        return EXIT_CRASH
    for line in notes:
        print(f"note: {line}")
    for line in hits:
        print(f"leak: {line}")
    print(f"{len(hits)} leak(s), {len(notes)} note(s)")
    return EXIT_HITS if hits else EXIT_CLEAN


# ---------------------------------------------------------------------------------------------
# The share build

REPO = Path(__file__).resolve().parent.parent
MANIFEST = Path(__file__).resolve().parent / "share-manifest.json"
EXIT_VALIDATE_FAILED = 4
ZIP_TIME = (2026, 1, 1, 0, 0, 0)
ZIP_ATTR = 0o100644 << 16  # regular file, rw-r--r--, whatever the file mode on this machine
DEFAULT_OUT = Path(tempfile.gettempdir()) / "local-art-studio-share" / "local-art-studio"
MARKER = ".local-art-studio-share"  # in every output folder (not in the zip): "this folder is a build output"
ZIP_MARKER_SUFFIX = ".share-marker"  # sidecar next to a zip: holds that zip's sha256, so it may be replaced
DEFAULT_PACKAGE = "friend"
CLAUDE_AI_DIR = "claude-ai"
CLAUDE_AI_DESCRIPTION_MAX = 200  # claude.ai refuses a skill whose description is longer


class BuildError(Exception):
    """The build could not run (bad output path, dirty tree, no git, no deny-list). Exit code 2."""


class LeakRefusal(Exception):
    def __init__(self, hits):
        super().__init__(f"{len(hits)} leak(s)")
        self.hits = hits


def _git(repo, *args):
    try:
        done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise BuildError(f"git {args[0]} failed: {type(exc).__name__}") from None
    return done.stdout


def _git_names(repo, *args):
    return [n.decode("utf-8") for n in _git(repo, *args).split(b"\0") if n]


def load_manifest(path=MANIFEST):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def package_spec(manifest, package=DEFAULT_PACKAGE):
    """The named package of the manifest: {"skills": [...], "description": str, "zip_stem": str}.

    A manifest without "packages" (an older one) is a single `friend` package made of its top-level "skills".
    """
    packages = manifest.get("packages")
    if packages is None:
        packages = {DEFAULT_PACKAGE: {"skills": manifest["skills"]}}
    if package not in packages:
        raise BuildError(f"unknown package {package!r} (known: {', '.join(sorted(packages))})")
    spec = packages[package]
    stem = "local-art-studio" if package == DEFAULT_PACKAGE else f"local-art-studio-{package}"
    return {"skills": list(spec["skills"]), "description": spec.get("description", manifest["plugin"]["description"]),
            "zip_stem": stem}


def share_files(repo, manifest, package=DEFAULT_PACKAGE):
    """Sorted repo-relative paths that ship: tracked, whitelisted, not ignored, not a cache."""
    tracked = set(_git_names(repo, "ls-files", "-z"))
    tracked -= set(_git_names(repo, "ls-files", "-z", "-ci", "--exclude-standard"))  # tracked yet .gitignore'd
    prefixes = tuple(f"skills/{name}/" for name in package_spec(manifest, package)["skills"])
    roots = set(manifest["root_files"])
    globs = manifest.get("exclude_globs", [])
    keep = [p for p in tracked if (p.startswith(prefixes) or p in roots) and not _excluded(p, globs)]
    return sorted(keep)


def dirty_paths(repo):
    """Tracked files that differ from HEAD (staged or not), as repo-relative paths."""
    out = _git(repo, "status", "--porcelain", "-z", "--untracked-files=no")
    entries = [e for e in out.split(b"\0") if e]
    paths = []
    for e in entries:
        text = e.decode("utf-8", "replace")
        if len(text) > 3 and text[2] == " " and text[0] in "MADRCTU? " and text[1] in "MADRCTU? ":
            paths.append(text[3:])
        else:  # the source half of a rename entry
            paths.append(text)
    return paths


def read_sources(repo, files, from_working_tree):
    """{path: bytes} for `files`: from HEAD through `git archive` (so .gitattributes eol rules apply and
    the bytes depend on the commit alone), or, with from_working_tree, from the files on disk."""
    repo = Path(repo)
    if from_working_tree:
        data = {}
        for rel in files:
            src = repo / rel
            if not src.is_file():
                raise BuildError("a tracked file is missing from the working tree")
            data[rel] = src.read_bytes()
        return data
    if not files:
        return {}
    tar = _git(repo, "archive", "--format=tar", "HEAD", "--", *files)
    data = {}
    with tarfile.open(fileobj=io.BytesIO(tar)) as tf:
        for member in tf:
            if member.isfile():
                data[member.name] = tf.extractfile(member).read()
    if set(data) != set(files):
        raise BuildError("git archive did not return exactly the whitelisted files")
    return data


def repo_commit(repo, dirty):
    return _git(repo, "rev-parse", "HEAD").decode().strip() + ("-dirty" if dirty else "")


def _dump(data):
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def plugin_documents(manifest, version, commit, package=DEFAULT_PACKAGE):
    """{path: bytes} of the generated files."""
    meta = manifest["plugin"]
    description = package_spec(manifest, package)["description"]
    return {
        ".claude-plugin/plugin.json": _dump(
            {"name": meta["name"], "version": version, "description": description}),
        ".claude-plugin/marketplace.json": _dump(
            {"name": meta["name"], "owner": {"name": meta["marketplace_owner"]}, "description": description,
             "plugins": [{"name": meta["name"], "source": "./", "description": description}]}),
        "VERSION": f"{commit}\n".encode("utf-8"),
    }


def write_zip_entries(entries, zip_path):
    """Deterministic zip of {name: bytes}: sorted names, forward slashes, fixed time, mode and comment."""
    names = sorted(entries)
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for name in names:
            info = zipfile.ZipInfo(name, ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = ZIP_ATTR
            info.create_system = 3
            info.comment = b""
            zf.writestr(info, entries[name], zipfile.ZIP_DEFLATED, 9)
        zf.comment = b""
    return names


def write_zip(folder, zip_path):
    """Deterministic zip of `folder` (the ownership marker excluded)."""
    names = sorted(p.relative_to(folder).as_posix() for p in Path(folder).rglob("*")
                   if p.is_file() and p.name != MARKER)
    return write_zip_entries({n: (Path(folder) / n).read_bytes() for n in names}, zip_path)


def skill_description(skill_md):
    """The frontmatter `description` of a SKILL.md (bytes or str), or None. Handles a plain or quoted value and a
    folded (>) or literal (|) block."""
    text = skill_md.decode("utf-8-sig") if isinstance(skill_md, (bytes, bytearray)) else skill_md
    lines = text.replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        return None
    body = []
    for line in lines[1:]:
        if line.strip() == "---":
            break
        body.append(line)
    else:
        return None
    for i, line in enumerate(body):
        m = re.match(r"description:\s*(.*)$", line)
        if not m:
            continue
        value = m.group(1).strip()
        if value[:1] in (">", "|"):
            block = []
            for nxt in body[i + 1:]:
                if nxt.strip() and not nxt.startswith((" ", "\t")):
                    break
                block.append(nxt.strip())
            return (" " if value[0] == ">" else "\n").join(b for b in block if b).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            inner = value[1:-1]
            if value[0] == "'":
                return inner.replace("''", "'")
            try:
                return json.loads(value)
            except ValueError:
                return inner
        return value
    return None


def check_descriptions(sources, skills, manifest):
    """BuildError naming the skill when it has no SKILL.md, or no claude.ai description in the manifest's
    `claude_ai_descriptions`, or that description is over the claude.ai limit. (The SKILL.md description itself
    stays long: it routes Claude Code, and the claude.ai zip carries the short one instead.)"""
    shorts = manifest.get("claude_ai_descriptions", {})
    for skill in skills:
        if f"skills/{skill}/SKILL.md" not in sources:
            raise BuildError(f"skill {skill} has no SKILL.md")
        desc = shorts.get(skill)
        if not desc or not desc.strip():
            raise BuildError(f"skill {skill}: no claude_ai_descriptions entry in the share manifest")
        if len(desc) > CLAUDE_AI_DESCRIPTION_MAX:
            raise BuildError(f"skill {skill}: the claude.ai description is {len(desc)} characters; "
                             f"claude.ai allows at most {CLAUDE_AI_DESCRIPTION_MAX}")
        if skill_description(sources[f"skills/{skill}/SKILL.md"]) is None:
            raise BuildError(f"skill {skill}: SKILL.md has no frontmatter description to replace")


def replace_description(skill_md, description):
    """`skill_md` (bytes) with only the frontmatter `description` replaced (a plain, quoted or block value alike).
    The new value is written as a double-quoted YAML scalar. Everything else, line endings included, is kept."""
    text = skill_md.decode("utf-8")
    bom = "\ufeff" if text.startswith("\ufeff") else ""
    lines = text[len(bom):].splitlines(keepends=True)
    eol = "\r\n" if lines and lines[0].endswith("\r\n") else "\n"
    end = next((n for n in range(1, len(lines)) if lines[n].strip() == "---"), None)
    if not lines or lines[0].strip() != "---" or end is None:
        raise BuildError("SKILL.md has no frontmatter")
    for n in range(1, end):
        if re.match(r"description:", lines[n]):
            stop = n + 1
            block = re.match(r"description:\s*[>|]", lines[n]) is not None
            while stop < end:
                if lines[stop].strip():
                    if not lines[stop].startswith((" ", "	")):
                        break
                    stop += 1
                    continue
                # a blank line inside a > or | block belongs to it when more of the block follows (as
                # skill_description reads it); a blank line before the next key stays
                more = next((k for k in range(stop, end) if lines[k].strip()), None)
                if not block or more is None or not lines[more].startswith((" ", "	")):
                    break
                stop = more
            lines[n:stop] = ["description: " + json.dumps(description, ensure_ascii=False) + eol]
            return (bom + "".join(lines)).encode("utf-8")
    raise BuildError("SKILL.md has no frontmatter description")


def claude_ai_entries(sources, skill, manifest=None):
    """{<skill>/<path>: bytes} for one skill's claude.ai zip: SKILL.md and the skill's folder, nothing else. With
    a manifest, the SKILL.md description becomes its claude_ai_descriptions entry."""
    prefix = f"skills/{skill}/"
    entries = {rel[len("skills/"):]: data for rel, data in sources.items() if rel.startswith(prefix)}
    if manifest is not None:
        key = f"{skill}/SKILL.md"
        entries[key] = replace_description(entries[key], manifest["claude_ai_descriptions"][skill])
    return entries


def validate_plugin(folder):
    """Run `claude plugin validate`. Returns (status, text): status is "passed", "failed" or "skipped"."""
    exe = shutil.which("claude")
    if not exe:
        return "skipped", "claude not on PATH"
    try:
        done = subprocess.run([exe, "plugin", "validate", str(folder)], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=180)
    except (OSError, subprocess.SubprocessError) as exc:
        return "failed", f"could not run: {type(exc).__name__}"
    text = (done.stdout + done.stderr).strip()
    return ("passed" if done.returncode == 0 else "failed"), text


def _is_link(path):
    """A symlink or (on Windows) a junction / other reparse point."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return os.path.islink(path) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _empty_folder(folder):
    for child in Path(folder).iterdir():
        if _is_link(child) or child.is_file():
            child.unlink()
        else:
            shutil.rmtree(child, ignore_errors=True)


def _prepare_out(out, repo):
    """The output folder as an absolute, unresolved path, after every safety check.

    Returns (out, existed, stale): `existed` is True when an empty folder (or an earlier build output) is reused;
    that folder is never deleted, only emptied on failure. `stale` is True when it still holds the earlier build:
    the caller empties it only after every other refusal check has passed, so a refused build changes nothing.
    """
    out = Path(os.path.abspath(out))
    resolved, repo_r, home = out.resolve(), Path(repo).resolve(), Path.home().resolve()
    if resolved.parent == resolved:
        raise BuildError("the output folder may not be a drive root")
    if resolved == home or resolved in home.parents:
        raise BuildError("the output folder may not be your home folder or one of its parents")
    if resolved.parent == home and resolved.name.lower() in ("desktop", "documents", "downloads"):
        raise BuildError("the output folder may not be Desktop, Documents or Downloads themselves")
    if resolved == repo_r or repo_r in resolved.parents or resolved in repo_r.parents:
        raise BuildError("the output folder may not be inside (or contain) the repo")
    if _is_link(out) or _is_link(out.parent):
        raise BuildError("the output folder (or its parent) is a link or junction")
    if out.exists():
        if not out.is_dir():
            raise BuildError("the output path is a file")
        if any(out.iterdir()):
            if not (out / MARKER).is_file():
                raise BuildError("the output folder exists, is not empty and is not an earlier share build")
            return out, True, True
        return out, True, False
    return out, False, False


def _check_zip_path(zip_path):
    """Refuse an existing zip that is not this tool's own earlier output (its sidecar holds its sha256)."""
    if not zip_path.exists() and not _is_link(zip_path):
        return
    side = zip_path.with_name(zip_path.name + ZIP_MARKER_SUFFIX)
    ok = zip_path.is_file() and not _is_link(zip_path) and side.is_file() \
        and side.read_text(encoding="utf-8").strip() == _sha256(zip_path)
    if not ok:
        raise BuildError("the zip path already exists and is not an earlier share build")


def _unscanned(notes):
    """The build error for a scan that could not check some file: a clean report would be a false promise."""
    shown = "; ".join(notes[:5]) + (f"; and {len(notes) - 5} more" if len(notes) > 5 else "")
    return BuildError(f"the leak scan could not check {len(notes)} file(s), so the share was not built: {shown}. "
                      "Run the build with a Python that has Pillow (the repo's .venv, or: pip install Pillow).")


def _remove_own_zip(zip_path, side):
    """Delete a zip (and its sidecar) only when the sidecar holds that zip's sha256, i.e. it is this tool's own
    earlier output. A zip without a matching sidecar is never touched."""
    try:
        if not zip_path.is_file() or _is_link(zip_path) or not side.is_file():
            return
        if side.read_text(encoding="utf-8").strip() != _sha256(zip_path):
            return
        zip_path.unlink()
        side.unlink()
    except OSError:
        pass


def _write_claude_ai(zip_dir, sources, skills, manifest):
    """Write zip_dir/<skill>.zip per skill (each holding only that skill), leak-scan each, and return their paths.

    A zip may replace only this tool's own earlier output. Every zip written by this call is removed again if any
    zip leaks or fails, so a refusal leaves no half set behind.
    """
    paths = [zip_dir / f"{skill}.zip" for skill in skills]
    for path in paths:
        _check_zip_path(path)
    written = []
    notes = []
    hits = []
    try:
        for skill, path in zip(skills, paths):
            entries = claude_ai_entries(sources, skill, manifest)
            write_zip_entries(entries, path)
            written.append(path)
            path.with_name(path.name + ZIP_MARKER_SUFFIX).write_text(_sha256(path) + "\n", encoding="utf-8", newline="\n")
            hits += [f"claude-ai/{h}" for h in leak_scan(path, notes, require_denylist=True)]
        if hits:
            raise LeakRefusal(hits)
        if notes:
            raise _unscanned(notes)
    except BaseException:
        for path in written:
            for f in (path, path.with_name(path.name + ZIP_MARKER_SUFFIX)):
                if f.exists():
                    f.unlink()
        raise
    _remove_stale_zips(zip_dir, paths)
    return paths


def _remove_stale_zips(zip_dir, keep):
    """After a good build, delete this tool's own earlier zips in zip_dir that the current package no longer has
    (a skill of a bigger package, such as wallpaper-engine-builder after friend replaces full). Only a zip whose
    sidecar holds its sha256 goes; any other file is left alone."""
    keep = {Path(p).name for p in keep}
    try:
        found = sorted(zip_dir.glob("*.zip"))
    except OSError:
        return
    for path in found:
        if path.name not in keep:
            _remove_own_zip(path, path.with_name(path.name + ZIP_MARKER_SUFFIX))


def build(out, make_zip=True, repo=REPO, manifest_path=MANIFEST, allow_dirty=False, log=print,
          package=DEFAULT_PACKAGE, claude_ai=False):
    """Build the share folder (and zip). Returns a dict of results; raises LeakRefusal or BuildError.

    `package` names a package of the manifest (friend, full). With `claude_ai`, also writes one zip per skill of
    the package into claude-ai/ next to the output folder.

    Content comes from HEAD (a dirty tree is refused unless allow_dirty, which reads the working tree and
    marks VERSION "-dirty"). On a leak or any failure, only what this run created is removed.
    """
    repo = Path(repo)
    manifest = load_manifest(manifest_path)
    if not leakpatterns.denylist():
        raise BuildError("deny-list missing or empty: the build refuses to run without it")
    dirty = dirty_paths(repo)
    if dirty and not allow_dirty:
        raise BuildError("the working tree is dirty (use --allow-dirty for a development build): "
                         + ", ".join(sorted(set(dirty))))
    spec = package_spec(manifest, package)
    files = share_files(repo, manifest, package)
    sources = read_sources(repo, files + [".claude-plugin/plugin.json"], bool(dirty))
    if claude_ai:
        check_descriptions(sources, spec["skills"], manifest)
    version = json.loads(sources[".claude-plugin/plugin.json"].decode("utf-8"))["version"]
    out, existed, stale = _prepare_out(out, repo)
    zip_path = out.parent / f"{spec['zip_stem']}-{version}.zip"
    side = zip_path.with_name(zip_path.name + ZIP_MARKER_SUFFIX)
    if make_zip:
        _check_zip_path(zip_path)
    if stale:
        _empty_folder(out)   # every refusal check has passed; only now is the earlier build replaced
    wrote_zip = False
    claude_ai_zips = []
    notes = []
    try:
        out.mkdir(parents=True, exist_ok=True)
        (out / MARKER).write_text("local-art-studio share build output\n", encoding="utf-8", newline="\n")
        documents = {rel: sources[rel] for rel in files}
        documents.update(plugin_documents(manifest, version, repo_commit(repo, bool(dirty)), package))
        for rel, content in documents.items():
            dest = out / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
        hits = leak_scan(out, notes, exclude_globs=manifest.get("exclude_globs", []), require_denylist=True)
        if notes and not hits:
            raise _unscanned(notes)
        if make_zip and not hits:
            wrote_zip = True
            write_zip(out, zip_path)
            side.write_text(_sha256(zip_path) + "\n", encoding="utf-8", newline="\n")
            hits += leak_scan(zip_path, notes, require_denylist=True)
        if hits:
            raise LeakRefusal(hits)
        if notes:
            raise _unscanned(notes)
        if claude_ai:
            claude_ai_zips = _write_claude_ai(out.parent / CLAUDE_AI_DIR, sources, spec["skills"], manifest)
    except BaseException as exc:
        if isinstance(exc, LeakRefusal) and not wrote_zip:
            _remove_own_zip(zip_path, side)   # an earlier build of ours must not outlive a refusal
        if wrote_zip:
            for path in (zip_path, side):
                if path.exists():
                    path.unlink()
        if out.is_dir():
            if existed:
                _empty_folder(out)
            else:
                shutil.rmtree(out, ignore_errors=True)
        raise
    status, text = validate_plugin(out)
    log(f"claude plugin validate: {status}")
    count = sum(1 for p in out.rglob("*") if p.is_file() and p.name != MARKER)
    return {"out": out, "zip": zip_path if make_zip else None, "files": count, "version": version,
            "claude_ai": claude_ai_zips, "package": package, "notes": notes, "validate": status, "validate_text": text, "dirty": bool(dirty)}


def default_out(package=DEFAULT_PACKAGE):
    return DEFAULT_OUT if package == DEFAULT_PACKAGE else DEFAULT_OUT.with_name(f"local-art-studio-{package}")


def build_main(argv):
    parser = argparse.ArgumentParser(prog="build_share.py", description="Build the share folder and zip.")
    parser.add_argument("--out", default=None, help=f"output folder (default {DEFAULT_OUT})")
    parser.add_argument("--package", default=DEFAULT_PACKAGE, help="which package to build (friend, full)")
    parser.add_argument("--claude-ai", action="store_true",
                        help="also write claude-ai/<skill>.zip per skill, for the claude.ai skill upload")
    parser.add_argument("--zip", action=argparse.BooleanOptionalAction, default=True, help="also write the zip")
    parser.add_argument("--allow-dirty", action="store_true",
                        help="build from the working tree even when tracked files differ from HEAD (development)")
    args = parser.parse_args(argv)
    try:
        result = build(args.out or default_out(args.package), args.zip, allow_dirty=args.allow_dirty,
                       package=args.package, claude_ai=args.claude_ai)
    except LeakRefusal as exc:
        for line in exc.hits:
            print(f"leak: {line}")
        print(f"refused: {len(exc.hits)} leak(s); output deleted", file=sys.stderr)
        return EXIT_HITS
    except (BuildError, ScanInputError) as exc:
        print(f"bad input: {exc}", file=sys.stderr)
        return EXIT_BAD_INPUT
    except Exception as exc:  # no traceback, which could carry a leaking name
        print(f"build crashed: {type(exc).__name__}", file=sys.stderr)
        return EXIT_CRASH
    for line in result["notes"]:
        print(f"note: {line}")
    print(f"folder: {result['out']}")
    if result["zip"]:
        print(f"zip: {result['zip']}")
    for path in result["claude_ai"]:
        print(f"claude.ai zip: {path}")
    print(f"{result['files']} file(s), version {result['version']}, leak scan clean, validate {result['validate']}"
          + (", DIRTY development build" if result["dirty"] else ""))
    if result["validate"] == "failed":
        print(result["validate_text"], file=sys.stderr)
        return EXIT_VALIDATE_FAILED
    return EXIT_CLEAN


def _safe_console():
    """File names in a report may not fit the console code page: print them escaped, never crash."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="backslashreplace")
        except (AttributeError, ValueError):
            pass


def main(argv=None):
    _safe_console()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["build"]:
        return build_main(argv[1:])
    if any(a == "--out" or a.startswith("--out=") or a in ("--zip", "--no-zip", "--allow-dirty", "--claude-ai")
           or a == "--package" or a.startswith("--package=") for a in argv):
        return build_main(argv)
    return scan_main(argv)


if __name__ == "__main__":
    sys.exit(main())
