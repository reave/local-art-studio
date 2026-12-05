"""A standalone HTML review page for a batch manifest.

build() reads the manifest and a selection file {intro, shown: {id: note}, rejected: {id: reason},
groups: [[title, [codes], intro], ...]}, marks the rejected candidates in the manifest, writes 1100 px JPEG
thumbnails beside the page and writes ONE self-contained HTML file: its own small CSS, no fonts, scripts or
network references. Every text that came from a person (prompts, notes, ids) is escaped. Needs Pillow only.
"""
import html
import os
import sys
import tempfile
from urllib.parse import quote

from PIL import Image

from lart_art import batch

THUMB_PX = 1100
THUMB_QUALITY = 85
_FLAT = (128, 128, 128)  # transparent pixels are shown over mid grey

CSS = """
:root{color-scheme:light dark;--bg:#f4f4f2;--fg:#1d1d1b;--mute:#6a6a66;--card:#fff;--line:#d8d8d3;--bad:#a4262c}
@media (prefers-color-scheme:dark){:root{--bg:#161616;--fg:#e8e8e4;--mute:#9a9a94;--card:#202020;--line:#383836;--bad:#e8777d}}
body{margin:0;padding:24px 20px 64px;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif}
h1{font-size:24px;margin:0 0 8px}
h2{font-size:18px;margin:32px 0 4px}
p{margin:0 0 12px;max-width:70ch}
main{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:16px;margin-top:12px}
figure{margin:0;background:var(--card);border:1px solid var(--line);border-radius:6px;overflow:hidden}
figure img{display:block;width:100%;height:auto}
figcaption{padding:8px 10px;font-size:13px}
figcaption span{color:var(--mute);white-space:nowrap}
.note{box-sizing:border-box;width:100%;margin-top:6px;padding:4px 6px;font:inherit;color:inherit;background:var(--bg);border:1px solid var(--line);border-radius:4px}
.missing{padding:40px 10px;text-align:center;color:var(--bad)}
ul.rejected{max-width:70ch;padding-left:20px}
ul.rejected li{margin:2px 0}
"""


def _e(text):
    return html.escape(str(text), quote=True)


def _thumb_name(rid):
    return "".join("_" if c in '<>:"/\\|?*' or ord(c) < 32 else c for c in str(rid)) + "_t.jpg"


def _flatten(im):
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGB", rgba.size, _FLAT)
        bg.paste(rgba, mask=rgba.getchannel("A"))
        return bg
    return im.convert("RGB")


def _save_thumb(src, dst):
    with Image.open(src) as im:
        t = _flatten(im)
    t.thumbnail((THUMB_PX, THUMB_PX), Image.LANCZOS)
    t.save(dst, "JPEG", quality=THUMB_QUALITY)


def build(manifest_path, selection_path, out_html):
    """Write the review page; returns {"shown", "rejected", "html", "thumbs"}. Raises ValueError for a shown id
    the manifest doesn't have. Rejecting touches only entries still marked candidate, and only those are listed and counted."""
    import json
    with open(selection_path, encoding="utf-8-sig") as f:
        sel = json.load(f)
    shown = sel.get("shown") or {}
    rejected = sel.get("rejected") or {}
    groups = sel.get("groups") or []
    base = os.path.dirname(os.path.abspath(manifest_path))

    def mark(m):
        byid = {a.get("id"): a for a in m["assets"]}
        missing = [rid for rid in shown if rid not in byid]
        if missing:
            raise ValueError(f"the selection shows id(s) the manifest doesn't have: {', '.join(missing)}")
        for rid, reason in rejected.items():
            a = byid.get(rid)
            if a and a.get("status") == "candidate":
                a["status"], a["reject_reason"] = "rejected", reason
        for rid in shown:
            byid[rid]["shown"] = True
        return {rid: dict(byid[rid]) for rid in list(shown) + list(rejected) if rid in byid}

    entries = batch.update_manifest(manifest_path, mark)

    rejected = {rid: r for rid, r in rejected.items() if entries.get(rid, {}).get("status") == "rejected"}
    out_html = os.path.abspath(out_html)
    page_dir = os.path.dirname(out_html)
    thumbs_name = os.path.splitext(os.path.basename(out_html))[0] + "_files"
    thumbs_dir = os.path.join(page_dir, thumbs_name)
    os.makedirs(thumbs_dir, exist_ok=True)

    def figure(rid, note):
        a = entries[rid]
        src = os.path.normpath(os.path.join(base, a.get("file") or ""))
        field = (f'<br><input class="note" type="text" placeholder="keep / reject: why" aria-label="note for {_e(rid)}">'
                 if sel.get("note_field") else "")
        cap = f"<figcaption><b>{_e(rid)}</b> {_e(note)} <span>seed {_e(a.get('seed'))}</span>{field}</figcaption>"
        if not a.get("file") or not os.path.isfile(src):
            print(f"review: {rid}: image file is missing: {src}", file=sys.stderr)
            return f'<figure><div class="missing">file missing</div>{cap}</figure>'
        name = _thumb_name(rid)
        _save_thumb(src, os.path.join(thumbs_dir, name))
        thumb = f"{quote(thumbs_name)}/{quote(name)}"
        full = quote(os.path.relpath(src, page_dir).replace(os.sep, "/")) if _same_drive(src, page_dir) else ""
        img = f'<img src="{_e(thumb)}" alt="{_e(rid)}" loading="lazy">'
        link = f'<a href="{_e(full)}">{img}</a>' if full else img
        return f"<figure>{link}{cap}</figure>"

    parts = [f"<h1>{_e(sel.get('title') or 'Review')}</h1>"]
    if sel.get("intro"):
        parts.append(f"<p>{_e(sel['intro'])}</p>")
    placed = set()
    for title, codes, intro in (list(g) + [""] * (3 - len(g)) for g in groups):
        ids = [rid for rid in shown if entries[rid].get("code") in codes]
        placed.update(ids)
        parts.append(f"<h2>{_e(title)}</h2>" + (f"<p>{_e(intro)}</p>" if intro else ""))
        parts.append("<main>" + "".join(figure(rid, shown[rid]) for rid in ids) + "</main>")
    loose = [rid for rid in shown if rid not in placed]
    if loose:
        parts.append(f"<h2>{'Other' if groups else 'Shown'}</h2>")
        parts.append("<main>" + "".join(figure(rid, shown[rid]) for rid in loose) + "</main>")
    if rejected:
        parts.append("<h2>Rejected</h2><ul class=\"rejected\">")
        parts += [f"<li><b>{_e(rid)}</b> {_e(reason)}</li>" for rid, reason in rejected.items()]
        parts.append("</ul>")

    doc = ("<!doctype html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
           "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
           f"<title>{_e(sel.get('title') or 'Review')}</title><style>{CSS}</style></head><body>\n"
           + "\n".join(parts) + "\n</body></html>\n")
    fd, tmp = tempfile.mkstemp(dir=page_dir, prefix=os.path.basename(out_html) + ".", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(doc)
    os.replace(tmp, out_html)
    return {"shown": len(shown), "rejected": len(rejected), "html": out_html, "thumbs": thumbs_dir}


def _same_drive(a, b):
    return os.path.splitdrive(a)[0].lower() == os.path.splitdrive(b)[0].lower()
