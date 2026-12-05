"""Pure-Python glTF 2.0 binary (GLB) writer and an independent minimal reader.

Units are the caller's: the tabletop scene is metres, Y-up. UVs are written as given
(glTF's V axis points down, the same as image rows, so pixel-space UVs need no flip).

Textures larger than ``max_texture_px`` on either side are downscaled with LANCZOS so
viewers do not refuse them; the factor is reported in ``GlbInfo.texture_scale``.
"""
from __future__ import annotations

import io
import json
import os
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

GLB_MAGIC = 0x46546C67  # "glTF"
CHUNK_JSON = 0x4E4F534A
CHUNK_BIN = 0x004E4942
TARGET_ARRAY = 34962
TARGET_ELEMENT = 34963
CT_UBYTE, CT_UINT, CT_FLOAT = 5121, 5125, 5126


@dataclass
class Mesh:
    positions: np.ndarray            # float32 Nx3
    normals: np.ndarray              # float32 Nx3
    uvs: np.ndarray | None           # float32 Nx2
    colors: np.ndarray | None        # uint8 Nx4
    indices: np.ndarray              # uint32 Mx3
    material: str = "default"


@dataclass
class Material:
    base_color_png: bytes | None = None
    factor: tuple = (1.0, 1.0, 1.0, 1.0)
    double_sided: bool = False


@dataclass
class Node:
    name: str
    mesh: Mesh
    translation: tuple = (0.0, 0.0, 0.0)
    rotation_quat: tuple = (0.0, 0.0, 0.0, 1.0)   # x, y, z, w
    scale: tuple = (1.0, 1.0, 1.0)


@dataclass
class GlbInfo:
    bytes: int
    texture_px: int          # longest side of the largest embedded texture, 0 when none
    texture_scale: float     # new / old size of the most-downscaled texture, 1.0 when untouched


def require_finite(positions, what="mesh") -> None:
    """Raise ValueError when any coordinate is NaN or infinite."""
    if not np.isfinite(np.asarray(positions, dtype=np.float64)).all():
        raise ValueError(f"{what} has NaN or infinite positions")


def atomic_write_bytes(path, data: bytes) -> None:
    """Write via a temp file in the same folder, then os.replace, so a killed run never leaves a
    truncated file at the final name."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def flat_shaded(positions, faces, material="default", uvs=None, colors=None) -> Mesh:
    """Build a flat-shaded Mesh: every triangle gets its own three vertices and a face normal.

    ``positions`` is Kx3, ``faces`` Mx3 indices into it; ``uvs``/``colors`` are per source vertex.
    Zero-area triangles are kept and get the fallback normal (0, 1, 0), so every normal is unit length.
    """
    pos = np.asarray(positions, dtype=np.float32)
    f = np.asarray(faces, dtype=np.int64).reshape(-1, 3)
    p = pos[f].astype(np.float64)                           # M x 3 x 3
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    n = np.divide(n, ln, out=np.zeros_like(n), where=ln > 0)
    n[(ln <= 0)[:, 0]] = (0.0, 1.0, 0.0)
    flat = f.reshape(-1)
    return Mesh(
        positions=pos[flat],
        normals=np.repeat(n.astype(np.float32), 3, axis=0),
        uvs=None if uvs is None else np.asarray(uvs, dtype=np.float32)[flat],
        colors=None if colors is None else np.asarray(colors, dtype=np.uint8)[flat],
        indices=np.arange(len(flat), dtype=np.uint32).reshape(-1, 3),
        material=material,
    )


def _png_size(data: bytes) -> tuple[int, int]:
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        raise ValueError("base_color_png is not a PNG")
    return struct.unpack(">II", data[16:24])


LOCAL_MAX_PIXELS = 200_000_000


def _to_rgb(im):
    """RGB or RGBA, so LANCZOS never silently falls back to NEAREST (P, I;16) and the glTF texture is 8-bit."""
    from PIL import Image

    if im.mode.startswith("I"):                     # I, I;16, I;16L, I;16B
        a = np.asarray(im, dtype=np.float64)
        if a.size and a.max() > 255:
            a = a / 257.0 if a.max() <= 65535 else a / a.max() * 255.0
        im = Image.fromarray(np.clip(np.rint(a), 0, 255).astype(np.uint8), "L")
    if im.mode in ("RGB", "RGBA"):
        return im
    alpha = im.mode in ("LA", "PA", "RGBa", "La") or "transparency" in im.info
    return im.convert("RGBA" if alpha else "RGB")


def _cap_texture(png: bytes, max_px: int) -> tuple[bytes, int, float]:
    """Return (png, longest_side, scale); decodes only when the image is over the cap."""
    w, h = _png_size(png)
    longest = max(w, h)
    if longest <= max_px:
        return png, longest, 1.0
    from PIL import Image

    scale = max_px / longest
    nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
    old_cap = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = LOCAL_MAX_PIXELS      # local-ai-art's 200 MP rule, not Pillow's default
    try:
        with Image.open(io.BytesIO(png)) as im:
            im.load()
            out = _to_rgb(im).resize((nw, nh), Image.LANCZOS)
    except Image.DecompressionBombError:
        raise ValueError(f"texture {w}x{h} is over {LOCAL_MAX_PIXELS // 1_000_000} MP") from None
    finally:
        Image.MAX_IMAGE_PIXELS = old_cap
    buf = io.BytesIO()
    out.save(buf, format="PNG", compress_level=1)
    return buf.getvalue(), max(nw, nh), scale


def _pad4(b: bytes, fill: bytes) -> bytes:
    return b + fill * (-len(b) % 4)


def _gnode(n, mesh_index: int) -> dict:
    gn = {"name": n.name, "mesh": mesh_index}
    if tuple(n.translation) != (0.0, 0.0, 0.0):
        gn["translation"] = [float(x) for x in n.translation]
    if tuple(n.rotation_quat) != (0.0, 0.0, 0.0, 1.0):
        gn["rotation"] = [float(x) for x in n.rotation_quat]
    if tuple(n.scale) != (1.0, 1.0, 1.0):
        gn["scale"] = [float(x) for x in n.scale]
    return gn


def write_glb(nodes, materials, out, *, max_texture_px: int = 8192) -> GlbInfo:
    out = Path(out)
    nodes = list(nodes)
    if not nodes:
        raise ValueError("write_glb: scene has no nodes")
    for n in nodes:
        if len(n.mesh.positions) == 0 or len(n.mesh.indices) == 0:
            raise ValueError(f"node {n.name!r}: mesh is empty")
        require_finite(n.mesh.positions, f"node {n.name!r}")
    blob = bytearray()
    views: list[dict] = []
    accessors: list[dict] = []

    def add_view(data: bytes, target=None) -> int:
        while len(blob) % 4:
            blob.append(0)
        v = {"buffer": 0, "byteOffset": len(blob), "byteLength": len(data)}
        if target:
            v["target"] = target
        blob.extend(data)
        views.append(v)
        return len(views) - 1

    def add_acc(arr: np.ndarray, ctype: int, typ: str, target, normalized=False, minmax=False) -> int:
        k = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[typ]
        a = {"bufferView": add_view(arr.tobytes(), target), "componentType": ctype,
             "count": int(arr.size // k), "type": typ}
        if normalized:
            a["normalized"] = True
        if minmax:
            a["min"] = [float(x) for x in arr.reshape(-1, k).min(axis=0)]
            a["max"] = [float(x) for x in arr.reshape(-1, k).max(axis=0)]
        accessors.append(a)
        return len(accessors) - 1

    images, textures, mats = [], [], []
    mat_index: dict[str, int] = {}
    tex_px, tex_scale = 0, 1.0
    for name, m in materials.items():
        pbr = {"baseColorFactor": [float(x) for x in m.factor], "metallicFactor": 0.0, "roughnessFactor": 1.0}
        if m.base_color_png is not None:
            png, longest, scale = _cap_texture(m.base_color_png, max_texture_px)
            tex_px = max(tex_px, longest)
            tex_scale = min(tex_scale, scale)
            images.append({"bufferView": add_view(png), "mimeType": "image/png", "name": name})
            textures.append({"source": len(images) - 1, "sampler": 0})
            pbr["baseColorTexture"] = {"index": len(textures) - 1}
        gm = {"name": name, "pbrMetallicRoughness": pbr, "doubleSided": bool(m.double_sided)}
        if m.factor[3] < 1.0:
            gm["alphaMode"] = "BLEND"
        mat_index[name] = len(mats)
        mats.append(gm)

    meshes, gnodes = [], []
    mesh_of: dict[int, int] = {}           # id(Mesh) -> glTF mesh index, so a shared Mesh is written once
    for n in nodes:
        mesh = n.mesh
        if mesh.material not in mat_index:
            raise ValueError(f"node {n.name!r}: unknown material {mesh.material!r}")
        if id(mesh) in mesh_of:
            gnodes.append(_gnode(n, mesh_of[id(mesh)]))
            continue
        pos = np.ascontiguousarray(mesh.positions, dtype="<f4")
        attrs = {"POSITION": add_acc(pos, CT_FLOAT, "VEC3", TARGET_ARRAY, minmax=True),
                 "NORMAL": add_acc(np.ascontiguousarray(mesh.normals, dtype="<f4"), CT_FLOAT, "VEC3", TARGET_ARRAY)}
        if mesh.uvs is not None:
            attrs["TEXCOORD_0"] = add_acc(np.ascontiguousarray(mesh.uvs, dtype="<f4"), CT_FLOAT, "VEC2", TARGET_ARRAY)
        if mesh.colors is not None:
            attrs["COLOR_0"] = add_acc(np.ascontiguousarray(mesh.colors, dtype=np.uint8), CT_UBYTE, "VEC4",
                                       TARGET_ARRAY, normalized=True)
        idx = np.ascontiguousarray(mesh.indices, dtype="<u4").reshape(-1)
        ia = add_acc(idx, CT_UINT, "SCALAR", TARGET_ELEMENT)
        meshes.append({"name": n.name, "primitives": [{"attributes": attrs, "indices": ia,
                                                       "material": mat_index[mesh.material], "mode": 4}]})
        mesh_of[id(mesh)] = len(meshes) - 1
        gnodes.append(_gnode(n, len(meshes) - 1))

    while len(blob) % 4:
        blob.append(0)
    doc = {"asset": {"version": "2.0", "generator": "tabletop-maps"},
           "scene": 0, "scenes": [{"nodes": list(range(len(gnodes)))}], "nodes": gnodes,
           "meshes": meshes, "materials": mats, "accessors": accessors, "bufferViews": views,
           "buffers": [{"byteLength": len(blob)}]}
    if images:
        doc["images"], doc["textures"] = images, textures
        doc["samplers"] = [{"magFilter": 9729, "minFilter": 9729, "wrapS": 33071, "wrapT": 33071}]
    jb = _pad4(json.dumps(doc, separators=(",", ":")).encode("utf-8"), b" ")
    bb = bytes(blob)
    total = 12 + 8 + len(jb) + 8 + len(bb)
    data = (struct.pack("<III", GLB_MAGIC, 2, total)
            + struct.pack("<II", len(jb), CHUNK_JSON) + jb
            + struct.pack("<II", len(bb), CHUNK_BIN) + bb)
    atomic_write_bytes(out, data)
    return GlbInfo(bytes=total, texture_px=tex_px, texture_scale=tex_scale)


_COMP = {5120: "i1", 5121: "u1", 5122: "i2", 5123: "u2", 5125: "u4", 5126: "f4"}
_NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def read_glb(path, *, decode_meshes: bool = True) -> dict:
    """Minimal, writer-independent reader. Returns {"json", "meshes", "images", "nodes"}.

    Each mesh entry is {"name", "material", "positions", "normals", "uvs", "colors", "indices"}
    (missing attributes are None; indices are Mx3). ``decode_meshes=False`` skips the mesh decoding (``meshes`` is
    then empty), which is the only way to read a meshopt- or Draco-compressed file: its buffer views hold
    compressed bytes this reader does not decode. An image stored by ``uri`` (not in the file) reads as ``b""``.
    """
    raw = Path(path).read_bytes()
    magic, version, length = struct.unpack_from("<III", raw, 0)
    if magic != GLB_MAGIC or version != 2:
        raise ValueError("not a glTF 2.0 binary")
    if length != len(raw):
        raise ValueError(f"header length {length} != file size {len(raw)}")
    off, doc, binchunk = 12, None, b""
    while off < length:
        clen, ctype = struct.unpack_from("<II", raw, off)
        body = raw[off + 8: off + 8 + clen]
        if ctype == CHUNK_JSON:
            doc = json.loads(body.decode("utf-8"))
        elif ctype == CHUNK_BIN:
            binchunk = body
        off += 8 + clen
    if doc is None:
        raise ValueError("no JSON chunk")

    def view_bytes(i):
        v = doc["bufferViews"][i]
        s = v.get("byteOffset", 0)
        return binchunk[s: s + v["byteLength"]], v

    def accessor(i):
        a = doc["accessors"][i]
        body, v = view_bytes(a["bufferView"])
        n, k = a["count"], _NCOMP[a["type"]]
        dt = np.dtype("<" + _COMP[a["componentType"]])
        start = a.get("byteOffset", 0)
        stride = v.get("byteStride") or dt.itemsize * k
        if stride == dt.itemsize * k:
            arr = np.frombuffer(body, dtype=dt, count=n * k, offset=start).reshape(n, k)
        else:
            arr = np.stack([np.frombuffer(body, dtype=dt, count=k, offset=start + j * stride)
                            for j in range(n)]) if n else np.zeros((0, k), dt)
        return arr[:, 0].copy() if k == 1 else arr.copy()

    meshes = []
    for m in (doc.get("meshes", []) if decode_meshes else []):
        p = m["primitives"][0]
        at = p["attributes"]

        def get(key):
            return accessor(at[key]) if key in at else None

        meshes.append({"name": m.get("name"), "material": p.get("material"),
                       "positions": get("POSITION"), "normals": get("NORMAL"),
                       "uvs": get("TEXCOORD_0"), "colors": get("COLOR_0"),
                       "indices": accessor(p["indices"]).reshape(-1, 3)})
    images = [view_bytes(im["bufferView"])[0] if "bufferView" in im else b"" for im in doc.get("images", [])]
    return {"json": doc, "meshes": meshes, "images": images, "nodes": doc.get("nodes", [])}
