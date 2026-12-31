"""Gaussian splat import against a real Houdini 22 without a window, with a
small synthetic splat .ply written here. Not part of `unittest discover` (it
uses a Houdini licence).

    .venv/Scripts/python.exe tests/real_splats.py -v
"""

from __future__ import annotations

import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import headless  # noqa: E402

houdini: headless.Houdini | None = None
TMP = Path(tempfile.mkdtemp(prefix="splat_probe_"))
PROPS = ["x", "y", "z", "nx", "ny", "nz", "f_dc_0", "f_dc_1", "f_dc_2", "opacity",
         "scale_0", "scale_1", "scale_2", "rot_0", "rot_1", "rot_2", "rot_3"]
FLOOR = 3.0     # the fake scene sits on a floor 3 splat units below its origin


def write_splat(path: Path, count: int = 600, y_down: bool = False, extra_props=()) -> None:
    """A floor disc and a pillar, 0.05 units per splat, opacity 2 before sigmoid."""
    import math
    import random
    rng = random.Random(4)
    rows = []
    for _ in range(count):
        if rng.random() < 0.7:     # floor, radius 4
            r, a = 4 * math.sqrt(rng.random()), rng.random() * 6.2832
            x, y, z = 7 + r * math.cos(a), -FLOOR + rng.uniform(0, 0.02), r * math.sin(a)
        else:                      # pillar 1 unit wide, 2 tall
            x, y, z = 7 + rng.uniform(-.5, .5), -FLOOR + rng.uniform(0, 2), rng.uniform(-.5, .5)
        if y_down:
            y = -y
        rows.append([x, y, z, 0, 0, 0, rng.random(), rng.random(), rng.random(), 2.0,
                     math.log(0.05), math.log(0.05), math.log(0.05), 1, 0, 0, 0])
    props = PROPS + list(extra_props)
    head = ("ply\nformat binary_little_endian 1.0\n"
            f"element vertex {count}\n" +
            "".join(f"property float {p}\n" for p in props) + "end_header\n")
    with open(path, "wb") as handle:
        handle.write(head.encode())
        for row in rows:
            handle.write(struct.pack("<%df" % len(props), *(row + [0.0] * len(extra_props))))


def write_glb(path: Path, floor_y: float) -> None:
    """One triangle on the floor, standing in for a collision mesh."""
    verts = struct.pack("<9f", 0, floor_y, 0, 8, floor_y, 0, 0, floor_y, 8)
    blob = verts + struct.pack("<3H", 0, 1, 2) + b"\0\0"
    doc = {"asset": {"version": "2.0"}, "buffers": [{"byteLength": len(blob)}],
           "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 36},
                           {"buffer": 0, "byteOffset": 36, "byteLength": 6}],
           "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3",
                          "min": [0, floor_y, 0], "max": [8, floor_y, 8]},
                         {"bufferView": 1, "componentType": 5123, "count": 3, "type": "SCALAR"}],
           "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
           "nodes": [{"mesh": 0}], "scenes": [{"nodes": [0]}], "scene": 0}
    js = json.dumps(doc).encode()
    js += b" " * ((4 - len(js) % 4) % 4)
    body = struct.pack("<I", len(js)) + b"JSON" + js + struct.pack("<I", len(blob)) + b"BIN\0" + blob
    path.write_bytes(b"glTF" + struct.pack("<II", 2, 12 + len(body)) + body)


def setUpModule():
    global houdini
    if headless.find_hython() is None:
        raise unittest.SkipTest("hython not found")
    houdini = headless.Houdini().__enter__()
    houdini.value("import houdini_copilot_bridge.handlers.splat_handlers", "1")


def tearDownModule():
    if houdini is not None:
        houdini.__exit__(None, None, None)


def run(params):
    reply = houdini.execute("splats.import_gaussian_splat", params)
    return reply


def data(reply):
    assert reply.get("status") == "success", reply
    return reply["data"]


class SplatImport(unittest.TestCase):
    def test_native_nodes_exist(self):
        found = houdini.value(
            "import hou\n"
            "names = [('Sop','bakegsplat'),('Cop','rasterizegsplats'),('Top','ml_traingsplats')]\n"
            "cats = {'Sop': hou.sopNodeTypeCategory(), 'Cop': hou.copNodeTypeCategory(),"
            " 'Top': hou.topNodeTypeCategory()}\n"
            "ok = all(cats[c].nodeTypes().get(n) is not None for c, n in names)",
            "ok")
        self.assertTrue(found)

    def test_ground_goes_to_zero_and_middle_to_origin(self):
        path = TMP / "a.ply"
        write_splat(path)
        out = data(run({"file_path": str(path), "node_name": "splat_a"}))
        box = out["box_m"]
        self.assertAlmostEqual(box["min"][1], 0.0, delta=0.05)       # the floor, not a floater
        self.assertAlmostEqual(box["max"][1], 2.0, delta=0.1)        # the pillar
        self.assertAlmostEqual((box["min"][0] + box["max"][0]) / 2, 0.0, delta=0.6)
        self.assertEqual(out["points"], 600)
        self.assertEqual(out["output"], "/obj/splat_a/OUT_SPLAT")

    def test_houdini_gsplat_attributes_are_there(self):
        path = TMP / "b.ply"
        write_splat(path)
        data(run({"file_path": str(path), "node_name": "splat_b"}))
        code = ("import hou\n"
                "g = hou.node('/obj/splat_b/OUT_SPLAT').geometry()\n"
                "names = sorted(a.name() for a in g.pointAttribs())\n"
                "alpha = g.points()[0].attribValue('GS_Alpha')")
        self.assertEqual(houdini.value(code, "names"),
                         ["Cd", "GS_Alpha", "P", "orient", "scale"])
        self.assertAlmostEqual(houdini.value(code, "alpha"), 0.8808, places=3)   # sigmoid(2)

    def test_scale_moves_positions_and_splat_sizes_together(self):
        path = TMP / "c.ply"
        write_splat(path)
        out = data(run({"file_path": str(path), "node_name": "splat_c", "scale": 0.5}))
        self.assertAlmostEqual(out["box_m"]["max"][1], 1.0, delta=0.1)
        size = houdini.value(
            "import hou\n"
            "s = hou.node('/obj/splat_c/OUT_SPLAT').geometry().points()[0].attribValue('scale')",
            "round(s[0], 4)")
        self.assertAlmostEqual(size, 0.025, places=4)       # 0.05 splat units * 0.5 m

    def test_y_down_file_is_stood_up(self):
        path = TMP / "d.ply"
        write_splat(path, y_down=True)
        out = data(run({"file_path": str(path), "node_name": "splat_d", "up_axis": "-y"}))
        self.assertAlmostEqual(out["box_m"]["min"][1], 0.0, delta=0.05)
        self.assertAlmostEqual(out["box_m"]["max"][1], 2.0, delta=0.1)

    def test_collision_mesh_is_placed_by_the_same_transform(self):
        path, glb = TMP / "e.ply", TMP / "e.glb"
        write_splat(path)
        write_glb(glb, -FLOOR)
        out = data(run({"file_path": str(path), "node_name": "splat_e",
                        "collision_mesh_path": str(glb)}))
        self.assertAlmostEqual(out["collision"]["box_m"]["min"][1], 0.0, delta=0.05)
        self.assertEqual(out["collision"]["prims"], 1)

    def test_stage_import_makes_a_gaussian_splat_prim(self):
        path = TMP / "f.ply"
        write_splat(path)
        out = data(run({"file_path": str(path), "node_name": "splat_f", "to_stage": True}))
        types = houdini.value(
            "import hou\n"
            f"st = hou.node('{out['stage_node']}').stage()\n"
            "kinds = [p.GetTypeName() for p in st.Traverse()]",
            "kinds")
        self.assertIn("ParticleField3DGaussianSplat", types)

    def test_a_plain_point_ply_warns(self):
        path = TMP / "g.ply"
        path.write_bytes(b"ply\nformat ascii 1.0\nelement vertex 2\nproperty float x\n"
                         b"property float y\nproperty float z\nend_header\n0 0 0\n1 1 1\n")
        out = data(run({"file_path": str(path), "node_name": "splat_g"}))
        self.assertTrue(any("not a trained splat" in w for w in out["warnings"]))

    def test_bad_input_is_refused(self):
        self.assertNotEqual(run({"file_path": str(TMP / "none.ply"), "node_name": "x"}).get("status"),
                            "success")


if __name__ == "__main__":
    unittest.main()
