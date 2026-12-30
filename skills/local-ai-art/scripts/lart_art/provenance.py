"""Which model files made a picture: read from the record in a file, and written into the files this skill saves.

ComfyUI writes its graph into every PNG, WebP and MP4 it saves, so the weights' file names can be read back out of the
bytes. A graph only names its own models, so a source image's record is carried along (`carry`), and a file this skill
saves itself gets one (`save_args`). motion-video's commercial check reads the same quoted names (video.mjs, madeWith).

Standard library only, apart from PIL in save_args.
"""
import json
import os
import re

KEY = "made_with"
NAME = r"[^\"\r\n]{1,300}\.(?:safetensors|ckpt|gguf|sft|pth?)"
_QUOTED = re.compile(rb'"(' + NAME.encode() + rb')\\?"', re.IGNORECASE)
_WHOLE = re.compile(NAME, re.IGNORECASE)
_PART = 32 * 1024 * 1024  # the record is at the start or the end of a file


def read(path):
    """The model file names recorded in a file, sorted. [] when it has no record."""
    with open(path, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        parts = [f.read(_PART if size > 2 * _PART else -1)]
        if size > 2 * _PART:
            f.seek(size - _PART)
            parts.append(f.read())
    return sorted({m.decode("utf-8", "replace").replace("\\\\", "\\") for p in parts for m in _QUOTED.findall(p)})


def prompt(path):
    """The positive prompt recorded in a picture ComfyUI saved, or None: the text behind its last sampler."""
    from PIL import Image
    try:
        with Image.open(path) as im:
            wf = json.loads(im.info.get("prompt") or "null")
    except (OSError, ValueError):
        return None
    if not isinstance(wf, dict):
        return None
    nodes = {k: (n.get("inputs") or {}) for k, n in wf.items() if isinstance(n, dict)}
    starts = [n["positive"] for _, n in sorted(nodes.items(), key=lambda kv: (len(kv[0]), kv[0]))
              if isinstance(n.get("positive"), list) and "seed" in n]
    link, seen = (starts[-1] if starts else None), set()
    while isinstance(link, list) and link and str(link[0]) in nodes and str(link[0]) not in seen:
        seen.add(str(link[0]))
        node = nodes[str(link[0])]
        if isinstance(node.get("text"), str):
            return node["text"].strip() or None
        link = node.get("positive") or node.get("conditioning")
    return None


def in_workflow(wf):
    """The model file names an API-format workflow uses, with the carried ones (see carry)."""
    found = set()

    def walk(v):
        if isinstance(v, str):
            if _WHOLE.fullmatch(v):
                found.add(v)
        elif isinstance(v, (dict, list)):
            for x in v.values() if isinstance(v, dict) else v:
                walk(x)
    walk(wf)
    return sorted(found)


def carry(wf, sources):
    """`wf` with each node that loads a staged file of `sources` ({input name: [model file names]}) noting them in its
    _meta. ComfyUI ignores _meta but saves it with the graph, so the result names what made its source too."""
    out = {}
    for nid, node in wf.items():
        used = {n for v in (node.get("inputs") or {}).values() if isinstance(v, str) for n in sources.get(v, ())}
        out[nid] = {**node, "_meta": {**(node.get("_meta") or {}), KEY: sorted(used)}} if used else node
    return out


def save_args(names, path):
    """Keyword arguments for PIL's Image.save that write the record into a .png or .webp; {} when there is none."""
    if not names:
        return {}
    text = json.dumps(sorted(names))
    if os.path.splitext(path)[1].lower() == ".webp":
        from PIL import Image
        exif = Image.Exif()
        exif[0x010F] = f"{KEY}:{text}"  # Make: the tag ComfyUI uses for its own WebP record
        return {"exif": exif}
    from PIL.PngImagePlugin import PngInfo
    info = PngInfo()
    info.add_text(KEY, text)
    return {"pnginfo": info}
