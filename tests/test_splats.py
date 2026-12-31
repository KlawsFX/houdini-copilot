"""Gaussian splat import without Houdini: the .ply header, up axis, ground
and middle, and the network the handler builds against a stand-in `hou`.

    .venv/Scripts/python.exe -m unittest tests.test_splats -v
"""

from __future__ import annotations

import enum
import os
import struct
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())  # never the real one
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
sys.path.insert(0, str(ROOT / "tools" / "mcp"))

from houdini_copilot_bridge import splat_ply  # noqa: E402

PROPS = ["x", "y", "z", "opacity", "scale_0", "scale_1", "scale_2",
         "rot_0", "rot_1", "rot_2", "rot_3", "f_dc_0", "f_dc_1", "f_dc_2"]


def write_ply(path: Path, props=PROPS, count=3) -> None:
    head = ("ply\nformat binary_little_endian 1.0\ncomment made by a test\n"
            f"element vertex {count}\n" + "".join(f"property float {p}\n" for p in props)
            + "end_header\n")
    path.write_bytes(head.encode() + struct.pack("<%df" % (len(props) * count),
                                                 *([0.0] * len(props) * count)))


class Header(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def test_reads_count_format_and_properties(self):
        write_ply(self.dir / "a.ply", count=7)
        head = splat_ply.read_ply_header(str(self.dir / "a.ply"))
        self.assertEqual((head["vertices"], head["format"]), (7, "binary_little_endian"))
        self.assertEqual(head["properties"], PROPS)

    def test_a_trained_splat_is_told_from_plain_points(self):
        write_ply(self.dir / "a.ply")
        write_ply(self.dir / "b.ply", props=["x", "y", "z"])
        splat = splat_ply.describe_splat(splat_ply.read_ply_header(str(self.dir / "a.ply")))
        plain = splat_ply.describe_splat(splat_ply.read_ply_header(str(self.dir / "b.ply")))
        self.assertTrue(splat["is_gsplat"])
        self.assertFalse(plain["is_gsplat"])
        self.assertEqual(sorted(plain["missing"]), ["colour", "opacity", "rotation", "scale"])

    def test_counts_spherical_harmonic_terms(self):
        write_ply(self.dir / "s.ply", props=PROPS + [f"f_rest_{i}" for i in range(45)])
        head = splat_ply.read_ply_header(str(self.dir / "s.ply"))
        self.assertEqual(splat_ply.describe_splat(head)["sh_coefficients"], 45)

    def test_not_a_ply_is_refused(self):
        (self.dir / "x.ply").write_bytes(b"hello world")
        with self.assertRaises(ValueError):
            splat_ply.read_ply_header(str(self.dir / "x.ply"))


class Placement(unittest.TestCase):
    def test_up_axes_turn_about_x(self):
        self.assertEqual([splat_ply.up_rotation(a) for a in ("y", "-y", "z", "-z", "+Y")],
                         [0.0, 180.0, -90.0, 90.0, 0.0])
        with self.assertRaises(ValueError):
            splat_ply.up_rotation("x")

    def test_ground_is_a_percentile_so_floaters_do_not_set_it(self):
        ys = [-40.0] + [2.0 + i * 0.001 for i in range(999)]       # one splat far below the floor
        place = splat_ply.placement([0.0] * 1000, ys, [0.0] * 1000, 1.0)
        self.assertAlmostEqual(place["ground"], 2.0, delta=0.02)
        self.assertAlmostEqual(place["shift"][1], -place["ground"])

    def test_middle_is_the_median(self):
        place = splat_ply.placement([10, 11, 12, 900], [0] * 4, [-5, -4, -3, 800], 0.0)
        self.assertEqual(place["shift"][0], -11.5)
        self.assertEqual(place["shift"][2], 3.5)
        keep = splat_ply.placement([10, 11, 12], [0] * 3, [1, 1, 1], 0.0, center=False)
        self.assertEqual((keep["shift"][0], keep["shift"][2]), (0.0, 0.0))

    def test_odd_sizes_are_flagged_only_when_scale_was_not_given(self):
        self.assertTrue(splat_ply.size_notes([900.0, 3.0, 800.0], False))
        self.assertFalse(splat_ply.size_notes([900.0, 3.0, 800.0], True))
        self.assertFalse(splat_ply.size_notes([8.0, 3.0, 6.0], False))


###### A stand-in for hou

class Parm:
    def __init__(self):
        self.value = None
        self.expression = None

    def set(self, value):
        self.value = value

    def setExpression(self, text, language=None):
        self.expression = text


class Box:
    def minvec(self): return (0.0, 0.0, 0.0)
    def maxvec(self): return (4.0, 2.0, 4.0)
    def sizevec(self): return (4.0, 2.0, 4.0)


class Geometry:
    def pointFloatAttribValues(self, name):
        return tuple(v for i in range(10) for v in (float(i), 3.0 + i * 0.1, 1.0))
    def boundingBox(self): return Box()
    def points(self): return [0] * 10
    def prims(self): return [0]


class Node:
    def __init__(self, kind, name, parent=None):
        self.kind, self._name, self.parent, self.kids = kind, name, parent, []
        self.parms = {}
        self.inputs = {}
        self.flags = {}
        self.destroyed = False

    def createNode(self, kind, name=None):
        node = Node(kind, name or kind, self)
        self.kids.append(node)
        return node

    def parm(self, name): return self.parms.setdefault(name, Parm())
    def setInput(self, index, node): self.inputs[index] = node
    def setDisplayFlag(self, on): self.flags["display"] = on
    def setRenderFlag(self, on): self.flags["render"] = on
    def setTemplateFlag(self, on): self.flags["template"] = on
    def children(self): return list(self.kids)
    def destroy(self): self.destroyed = True
    def cook(self, force=False): pass
    def errors(self): return ()
    def geometry(self): return Geometry()
    def layoutChildren(self): pass
    def path(self):
        if self.parent is None:
            return ""
        return self.parent.path() + "/" + self._name


class Group:
    def __enter__(self): return self
    def __exit__(self, *exc): return False


def install_fake_hou():
    root = Node("root", "")
    obj, stage = Node("obj", "obj", root), Node("stage", "stage", root)
    nodes = {"/obj": obj, "/stage": stage}

    hou = types.ModuleType("hou")
    hou.OperationFailed = type("OperationFailed", (Exception,), {})
    hou.SopNode = Node
    hou.undos = types.SimpleNamespace(group=lambda label: Group())
    hou.exprLanguage = enum.Enum("exprLanguage", "Hscript Python")

    def lookup(path):
        if path in nodes:
            return nodes[path]
        return next((k for k in obj.kids if k.path() == path), None)

    hou.node = lookup
    hou.test_root = root
    sys.modules["hou"] = hou
    for key in [k for k in sys.modules if k.startswith("houdini_copilot_bridge.handlers.splat")]:
        del sys.modules[key]
    import importlib
    package = importlib.import_module("houdini_copilot_bridge.handlers")
    if hasattr(package, "splat_handlers"):
        delattr(package, "splat_handlers")
    splat_handlers = importlib.import_module("houdini_copilot_bridge.handlers.splat_handlers")
    return hou, obj, stage, splat_handlers


class Handler(unittest.TestCase):
    def setUp(self):
        self.real = sys.modules.get("hou")
        self.hou, self.obj, self.stage, self.mod = install_fake_hou()
        self.dir = Path(tempfile.mkdtemp())
        write_ply(self.dir / "a.ply")
        (self.dir / "mesh.glb").write_bytes(b"glTF")

    def tearDown(self):
        if self.real is None:
            sys.modules.pop("hou", None)
        else:
            sys.modules["hou"] = self.real

    def run_import(self, **kw):
        return self.mod._import_splat(file_path=str(self.dir / "a.ply"), node_name="room", **kw)

    def kinds(self):
        return [k.kind for k in self.obj.kids[0].kids if not k.destroyed]

    def test_the_chain_is_file_bake_transform_wrangle_null(self):
        out = self.run_import()
        self.assertEqual(self.kinds(), ["file", "bakegsplat", "xform", "attribwrangle", "null"])
        self.assertEqual(out["output"], "/obj/room/OUT_SPLAT")
        geo = self.obj.kids[0]
        file_node, bake, move, fix, null = geo.kids
        self.assertIs(bake.inputs[0], file_node)
        self.assertIs(null.inputs[0], fix)
        self.assertTrue(null.flags["display"] and null.flags["render"])

    def test_scale_up_axis_and_ground_are_set_on_the_transform(self):
        self.run_import(scale=0.5, up_axis="-y")
        move = self.obj.kids[0].kids[2]
        self.assertEqual(move.parms["scale"].value, 0.5)
        self.assertEqual(move.parms["rx"].value, 180.0)
        self.assertAlmostEqual(move.parms["ty"].value, -3.0, delta=0.05)    # the lowest sample
        self.assertIn("../to_metres/scale", self.obj.kids[0].kids[3].parms["snippet"].value)

    def test_collision_mesh_follows_the_splat_transform(self):
        out = self.run_import(collision_mesh_path=str(self.dir / "mesh.glb"))
        geo = self.obj.kids[0]
        hold = [k for k in geo.kids if k.kind == "xform"][1]
        for parm in ("rx", "scale", "tx", "ty", "tz"):
            self.assertEqual(hold.parms[parm].expression, f"ch('../to_metres/{parm}')")
        self.assertTrue(geo.kids[-1].flags["template"])
        self.assertEqual(out["collision"]["output"], "/obj/room/OUT_COLLISION")

    def test_stage_import_is_only_added_on_request(self):
        self.assertNotIn("stage_node", self.run_import())
        self.obj.kids.clear()
        out = self.run_import(to_stage=True)
        self.assertEqual(self.stage.kids[0].kind, "sopimport")
        self.assertEqual(self.stage.kids[0].parms["soppath"].value, "/obj/room/OUT_SPLAT")
        self.assertEqual(out["stage_node"], "/stage/room_splat")

    def test_refuses_missing_files_bad_scale_bad_axis_and_a_taken_name(self):
        err = self.hou.OperationFailed
        with self.assertRaises(err):
            self.mod._import_splat(file_path=str(self.dir / "no.ply"), node_name="r")
        with self.assertRaises(err):
            self.run_import(scale=0)
        with self.assertRaises(err):
            self.run_import(up_axis="x")
        with self.assertRaises(err):
            self.run_import(collision_mesh_path=str(self.dir / "gone.glb"))
        self.run_import()
        with self.assertRaises(err):
            self.run_import()

    def test_a_plain_point_ply_gets_a_warning(self):
        write_ply(self.dir / "p.ply", props=["x", "y", "z"])
        out = self.mod._import_splat(file_path=str(self.dir / "p.ply"), node_name="pts")
        self.assertTrue(any("not a trained splat" in w for w in out["warnings"]))


class Offered(unittest.TestCase):
    def test_the_tool_forwards_every_argument(self):
        import asyncio
        from houdini_copilot_mcp.tools import splats

        sent = {}

        class Bridge:
            async def execute(self, command, params):
                sent.update(command=command, params=params)
                return {}

        splats._get_bridge = lambda ctx: Bridge()
        asyncio.run(splats.import_gaussian_splat(None, "a.ply", "room", scale=2.0))
        self.assertEqual(sent["command"], "splats.import_gaussian_splat")
        self.assertEqual(sent["params"]["scale"], 2.0)
        self.assertEqual(set(sent["params"]), {
            "file_path", "node_name", "collision_mesh_path", "scale", "up_axis",
            "ground_percentile", "center", "to_stage"})


if __name__ == "__main__":
    unittest.main()
