"""generate_3d and generate_3d_status against a real, windowless Houdini and a
local fake of the provider APIs (no network, no keys, no money). A GLB with an
embedded texture is "generated", downloaded, unpacked and imported through the
glTF SOP; the network, the units, the ground and the material are measured on
the nodes. Needs hython.

    .venv/Scripts/python.exe tests/real_model3d.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import fake_3d  # noqa: E402
import headless  # noqa: E402

houdini: headless.Houdini | None = None
server = None
requests: list = []
HOME = tempfile.mkdtemp()

SETUP = """
import importlib
from houdini_copilot_bridge import model3d_providers as p
import houdini_copilot_bridge.handlers.model3d_handlers as h
importlib.reload(h)
p.BASES['meshy'] = p.BASES['tripo'] = p.BASES['rodin'] = p.BASES['hunyuan'] = 'http://127.0.0.1:%d'
"""


def setUpModule():
    global houdini, server, requests
    server, port, requests = fake_3d.start(fake_3d.glb_bytes(size=(2.0, 4.0, 1.0), centre=(5.0, 10.0, -3.0)))
    os.environ.update({"HOUDINI_COPILOT_HOME": HOME, "MESHY_API_KEY": "test-key",
                       "TRIPO_API_KEY": "test-key", "RODIN_API_KEY": "test-key",
                       "HUNYUAN_SECRET_ID": "id", "HUNYUAN_SECRET_KEY": "secret"})
    houdini = headless.Houdini().__enter__()
    houdini.value(SETUP % port)


def tearDownModule():
    houdini.__exit__(None, None, None)
    server.shutdown()


def call(command: str, **params):
    reply = houdini.execute(command, params, timeout=120)
    return reply


class Model3D(unittest.TestCase):
    def test_a_costs_are_stated_before_anything_is_sent(self):
        before = len(requests)
        reply = call("model3d.generate", prompt="a red crate", provider="meshy")
        data = reply["data"]
        self.assertTrue(data["needs_confirmation"], reply)
        self.assertFalse(data["submitted"])
        self.assertEqual(len(requests), before)

    def test_b_full_import(self):
        reply = call("model3d.generate", prompt="a tall red crate", provider="meshy",
                     target_height_m=2.0, node_name="crate", confirm_spend=True)
        self.assertEqual(reply["status"], "success", reply)
        task = reply["data"]["task_id"]
        first = call("model3d.status", task_id=task)["data"]
        self.assertEqual(first["state"], "running", first)
        done = call("model3d.status", task_id=task)["data"]
        self.assertEqual(done["state"], "done", done)
        self.assertEqual(done["node"], "/obj/crate")
        # measured on the nodes, not read back from the reply
        out = houdini.value("", "[hou.node('/obj/crate').displayNode().type().name(),"
                            " sorted(c.name() for c in hou.node('/obj/crate').children()),"
                            " [round(v, 4) for v in hou.node('/obj/crate').displayNode().geometry().boundingBox().minvec()],"
                            " [round(v, 4) for v in hou.node('/obj/crate').displayNode().geometry().boundingBox().maxvec()],"
                            " hou.node('/obj/crate/normalise').errors(), hou.node('/obj/crate/import').errors()]")
        kind, names, low, high, e1, e2 = out
        self.assertEqual(kind, "pack")
        self.assertEqual(names, ["import", "materials", "normalise", "pack"])
        self.assertEqual((e1, e2), ([], []))
        # 4 m tall, scaled to 2 m: 1 x 2 x 0.5, base on y = 0, centred in x and z
        self.assertAlmostEqual(low[1], 0.0, places=3)
        self.assertAlmostEqual(high[1], 2.0, places=3)
        self.assertAlmostEqual(low[0], -0.5, places=3)
        self.assertAlmostEqual(high[0], 0.5, places=3)
        self.assertAlmostEqual(low[2], -0.25, places=3)
        self.assertAlmostEqual(high[2], 0.25, places=3)
        # the picture is a file the shader points at, the shader is assigned
        tex = houdini.value("", "[hou.node('/obj/crate/materials/paint').parm('basecolor_texture').eval(),"
                            " hou.node('/obj/crate/materials/paint').parm('basecolor_useTexture').eval(),"
                            " hou.node('/obj/crate/import').geometry().prims()[0].attribValue('shop_materialpath'),"
                            " hou.node('/obj/crate/pack').geometry().prims()[0].attribValue('shop_materialpath')]")
        self.assertTrue(tex[0].endswith(".png") and Path(tex[0]).is_file(), tex)
        self.assertEqual(tex[1], 1)
        self.assertEqual(tex[2], "/obj/crate/materials/paint")
        self.assertEqual(tex[3], "/obj/crate/materials/paint")
        # a second ask for the same job builds nothing new
        again = call("model3d.status", task_id=task)["data"]
        self.assertEqual(again["node"], "/obj/crate")
        self.assertEqual(houdini.value("", "len([c for c in hou.node('/obj').children() if c.name().startswith('crate')])"), 1)

    def test_c_no_target_keeps_metres_and_grounds(self):
        task = call("model3d.generate", prompt="second crate", provider="tripo",
                    node_name="crate2", confirm_spend=True)["data"]["task_id"]
        call("model3d.status", task_id=task)
        done = call("model3d.status", task_id=task)["data"]
        self.assertEqual(done["size_m"], [2.0, 4.0, 1.0], done)
        self.assertAlmostEqual(done["base_y"], 0.0, places=4)

    def test_d_pack_is_one_packed_prim(self):
        self.assertEqual(houdini.value("", "[str(p.type()) for p in hou.node('/obj/crate/pack').geometry().prims()]"),
                         ["primType.PackedGeometry"])


if __name__ == "__main__":
    unittest.main()
