"""A small textured GLB for the 3D import tests: a box of any size around any
centre, with UVs, one material and its picture embedded, as the generators
deliver them. The picture is written by hand, so no imaging library is needed.
"""

from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))

from houdini_copilot_bridge import glb_tools  # noqa: E402

FACES = [((0, 0, 1), [(-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)]),
         ((0, 0, -1), [(1, -1, -1), (-1, -1, -1), (-1, 1, -1), (1, 1, -1)]),
         ((1, 0, 0), [(1, -1, 1), (1, -1, -1), (1, 1, -1), (1, 1, 1)]),
         ((-1, 0, 0), [(-1, -1, -1), (-1, -1, 1), (-1, 1, 1), (-1, 1, -1)]),
         ((0, 1, 0), [(-1, 1, 1), (1, 1, 1), (1, 1, -1), (-1, 1, -1)]),
         ((0, -1, 0), [(-1, -1, -1), (1, -1, -1), (1, -1, 1), (-1, -1, 1)])]


def png_bytes(colour=(200, 40, 40), side: int = 8) -> bytes:
    """A flat-colour PNG."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    rows = b"".join(b"\0" + bytes(colour) * side for _ in range(side))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def make(path, size=(2.0, 4.0, 1.0), centre=(5.0, 10.0, -3.0), texture=True) -> None:
    sx, sy, sz = (s / 2 for s in size)
    cx, cy, cz = centre
    pos, uv, idx = [], [], []
    for _, quad in FACES:
        base = len(pos) // 3
        for (x, y, z), (u, v) in zip(quad, [(0, 0), (1, 0), (1, 1), (0, 1)]):
            pos += [cx + x * sx, cy + y * sy, cz + z * sz]
            uv += [u, v]
        idx += [base, base + 1, base + 2, base, base + 2, base + 3]
    pb = struct.pack(f"<{len(pos)}f", *pos)
    ub = struct.pack(f"<{len(uv)}f", *uv)
    ib = struct.pack(f"<{len(idx)}H", *idx)
    ib += b"\0" * (-len(ib) % 4)
    png = png_bytes() if texture else b""
    blob = pb + ub + ib + png
    views = [{"buffer": 0, "byteOffset": 0, "byteLength": len(pb)},
             {"buffer": 0, "byteOffset": len(pb), "byteLength": len(ub)},
             {"buffer": 0, "byteOffset": len(pb) + len(ub), "byteLength": len(idx) * 2}]
    pbr = {"metallicFactor": 0.0, "roughnessFactor": 0.6}
    doc = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
           "nodes": [{"mesh": 0, "name": "box"}],
           "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "TEXCOORD_0": 1},
                                       "indices": 2, "material": 0}]}],
           "materials": [{"name": "paint", "pbrMetallicRoughness": pbr}],
           "buffers": [{"byteLength": len(blob)}], "bufferViews": views,
           "accessors": [
               {"bufferView": 0, "componentType": 5126, "count": len(pos) // 3, "type": "VEC3",
                "min": [min(pos[0::3]), min(pos[1::3]), min(pos[2::3])],
                "max": [max(pos[0::3]), max(pos[1::3]), max(pos[2::3])]},
               {"bufferView": 1, "componentType": 5126, "count": len(uv) // 2, "type": "VEC2"},
               {"bufferView": 2, "componentType": 5123, "count": len(idx), "type": "SCALAR"}]}
    if texture:
        views.append({"buffer": 0, "byteOffset": len(pb) + len(ub) + len(ib), "byteLength": len(png)})
        pbr["baseColorTexture"] = {"index": 0}
        doc["textures"] = [{"source": 0}]
        doc["images"] = [{"bufferView": 3, "mimeType": "image/png"}]
    glb_tools.write_glb(path, doc, blob)


if __name__ == "__main__":
    make(sys.argv[1])
