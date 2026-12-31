"""Plain-Python glTF helpers (no Houdini): read a GLB, and unpack it to a
.gltf with its textures as files. Houdini's glTF SOP only imports textures
that are separate image files, and the generators return GLBs with the
pictures embedded, so the download is unpacked before it is imported.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

MAGIC = b"glTF"
JSON_CHUNK = 0x4E4F534A
BIN_CHUNK = 0x004E4942
EXTENSIONS = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}


def read_glb(path) -> tuple[dict, bytes]:
    """(json document, binary chunk) of a .glb file."""
    data = Path(path).read_bytes()
    if data[:4] != MAGIC or len(data) < 20:
        raise ValueError(f"{path} is not a GLB file")
    version, length = struct.unpack_from("<II", data, 4)
    if version != 2:
        raise ValueError(f"{path} is glTF version {version}; only 2 is supported")
    document, blob, offset = None, b"", 12
    while offset + 8 <= min(length, len(data)):
        size, kind = struct.unpack_from("<II", data, offset)
        body = data[offset + 8: offset + 8 + size]
        if kind == JSON_CHUNK:
            document = json.loads(body.decode("utf-8"))
        elif kind == BIN_CHUNK and not blob:
            blob = bytes(body)
        offset += 8 + size + (-size % 4)
    if document is None:
        raise ValueError(f"{path} has no JSON chunk")
    return document, blob


def write_glb(path, document: dict, blob: bytes = b"") -> None:
    """Write a .glb (used by the tests to make a small model)."""
    text = json.dumps(document, separators=(",", ":")).encode("utf-8")
    text += b" " * (-len(text) % 4)
    blob += b"\0" * (-len(blob) % 4)
    chunks = struct.pack("<II", len(text), JSON_CHUNK) + text
    if blob:
        chunks += struct.pack("<II", len(blob), BIN_CHUNK) + blob
    Path(path).write_bytes(MAGIC + struct.pack("<II", 2, 12 + len(chunks)) + chunks)


def unpack_glb(glb_path, out_dir) -> Path:
    """Write <name>.gltf, <name>.bin and each embedded image beside it, and
    return the .gltf path. The geometry is untouched; only where the bytes
    live changes."""
    document, blob = read_glb(glb_path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = Path(glb_path).stem
    views = document.get("bufferViews", [])
    for index, image in enumerate(document.get("images", [])):
        if "bufferView" not in image:
            continue                      # already a file or a data URI
        view = views[image["bufferView"]]
        start = int(view.get("byteOffset", 0))
        pixels = blob[start: start + int(view["byteLength"])]
        suffix = EXTENSIONS.get(image.get("mimeType", ""), ".png")
        name = f"{stem}_tex{index}{suffix}"
        (out / name).write_bytes(pixels)
        image["uri"] = name
        image.pop("bufferView", None)
    if blob:
        (out / f"{stem}.bin").write_bytes(blob)
        buffers = document.get("buffers") or [{}]
        buffers[0]["uri"] = f"{stem}.bin"
        buffers[0]["byteLength"] = len(blob)
        document["buffers"] = buffers
    gltf = out / f"{stem}.gltf"
    gltf.write_text(json.dumps(document), encoding="utf-8")
    return gltf
