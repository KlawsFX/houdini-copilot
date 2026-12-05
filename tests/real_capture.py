"""capture_screenshot in a real Houdini without a window: several captures in a
row work, show the scene, and leave it exactly as it was. Not part of
`unittest discover` (it uses a Houdini licence; each capture starts a short
child hython).

    .venv/Scripts/python.exe tests/real_capture.py -v\n"""

from __future__ import annotations

import base64
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import headless  # noqa: E402

houdini: headless.Houdini | None = None

STATE = """
def _state():
    nodes = sorted(n.path() for n in hou.node('/').allSubChildren(recurse_in_locked_nodes=False))
    return [hou.hipFile.name(), hou.hipFile.hasUnsavedChanges(), nodes,
            hash(hou.node('/obj').asCode(recurse=True)), hash(hou.node('/stage').asCode(recurse=True))]\n"""

# How varied the picture is: a flat colour has one value per channel.
PIXELS = """
from PIL import Image, ImageStat
with Image.open({path!r}) as _im:
    _im = _im.convert('RGB')
    _stat = ImageStat.Stat(_im)
    _pixels = [_im.size, [round(v, 1) for v in _stat.stddev], len(set(_im.getdata()))]\n"""


def setUpModule():
    global houdini
    if headless.find_hython() is None:
        raise unittest.SkipTest("hython not found")
    houdini = headless.Houdini().__enter__()


def tearDownModule():
    if houdini is not None:
        houdini.__exit__(None, None, None)


class HeadlessCapture(unittest.TestCase):
    def capture(self, path: str, look: bool, expect_size=(960, 540)) -> dict:
        started = time.time()
        reply = houdini.execute("viewport.capture_screenshot",
                                {"output_path": path, "look": look}, timeout=150)
        self.assertEqual(reply.get("status"), "success", str(reply)[:600])
        data = reply["data"]
        self.assertLess(time.time() - started, 60, "a capture took too long")
        self.assertTrue(data["file_exists"])
        self.assertTrue(data["image_base64"], "no image for the model")
        self.assertGreater(len(base64.b64decode(data["image_base64"])), 2000)
        size, spread, colours = houdini.value(PIXELS.format(path=data["output_path"]), "_pixels")
        self.assertEqual(size, list(expect_size))
        self.assertTrue(all(s > 8 for s in spread), f"nearly flat image: {spread}")
        self.assertGreater(colours, 200)
        return data

    def test_captures_in_a_row_leave_the_scene_alone(self):
        houdini.value(
            "from houdini_copilot import guard\n"
            "with guard.trusted():\n    hou.hipFile.clear(suppress_save_prompt=True)\n"
            "geo = hou.node('/obj').createNode('geo', 'toy')\n"
            "toy = geo.createNode('testgeometry_rubbertoy')\n"
            "dark = geo.createNode('color'); dark.setInput(0, toy)\n"
            "dark.parmTuple('color').set((0.05, 0.05, 0.06)); dark.setDisplayFlag(True)\n"
            "ground = hou.node('/obj').createNode('geo', 'ground').createNode('grid')\n"
            "ground.parmTuple('size').set((6, 6))\n" + STATE)
        before = houdini.value(STATE, "_state()")
        with tempfile.TemporaryDirectory() as folder:
            for index in range(5):
                path = (Path(folder) / f"shot{index}.png").as_posix()
                data = self.capture(path, look=index % 2 == 1)
                self.assertIn("note", data)
                if index % 2:
                    self.assertIn("ambient occlusion", data["look"])
                # The image lands where the handler was told, or in Copilot's
                # captures folder when the guard pins it there; the scratch
                # files go next to it and must be gone.
                written = Path(data["output_path"]).parent
                leftovers = [p.name for p in written.iterdir()
                             if p.name.startswith("copilot_capture_")]
                self.assertEqual(leftovers, [], "temp files were left behind")
        self.assertEqual(houdini.value(STATE, "_state()"), before)
        self.assertEqual(houdini.value("pass", "len(hou.node('/out').children())"), 0)

    def test_a_stage_is_captured_when_obj_shows_nothing(self):
        houdini.value(
            "from houdini_copilot import guard\n"
            "with guard.trusted():\n    hou.hipFile.clear(suppress_save_prompt=True)\n"
            "stage = hou.node('/stage')\n"
            "ball = stage.createNode('sphere'); ball.parm('primpath').set('/world/ball')\n"
            "floor = stage.createNode('cube'); floor.parm('primpath').set('/world/floor')\n"
            "floor.parmTuple('s').set((4, 0.1, 4)); floor.parmTuple('t').set((0, -1.05, 0))\n"
            "both = stage.createNode('merge'); both.setInput(0, ball); both.setInput(1, floor)\n"
            "both.setDisplayFlag(True)\n" + STATE)
        before = houdini.value(STATE, "_state()")
        with tempfile.TemporaryDirectory() as folder:
            self.capture((Path(folder) / "stage.jpg").as_posix(), look=False)
        self.assertEqual(houdini.value(STATE, "_state()"), before)

    def clear(self, code: str) -> None:
        houdini.value(
            "from houdini_copilot import guard\n"
            "from houdini_copilot_bridge import headless_capture\n"
            "headless_capture.chosen_camera = ''\n"
            "with guard.trusted():\n    hou.hipFile.clear(suppress_save_prompt=True)\n" + code)

    def test_the_scene_s_camera_lights_and_materials_are_in_the_picture(self):
        self.clear(
            "obj = hou.node('/obj')\n"
            "green = hou.node('/mat').createNode('principledshader::2.0', 'green')\n"
            "green.parmTuple('basecolor').set((0.03, 0.6, 0.03))\n"
            # The pig head brings its own materials, kept inside the asset.
            "pig = obj.createNode('geo', 'pig'); pig.createNode('testgeometry_pighead')\n"
            "pig.parm('ty').set(1)\n"
            "ground = obj.createNode('geo', 'ground')\n"
            "ground.createNode('grid').parmTuple('size').set((12, 12))\n"
            "ground.parm('shop_materialpath').set(green.path())\n"
            "rig = obj.createNode('null', 'rig'); rig.parm('ry').set(35)\n"
            "cam = obj.createNode('cam', 'shotcam'); cam.setInput(0, rig)\n"
            "cam.parmTuple('t').set((0, 1.2, 4)); cam.parmTuple('res').set((1000, 1000))\n"
            "sun = obj.createNode('hlight', 'sun'); sun.parm('light_type').set('distant')\n"
            "sun.parmTuple('r').set((-40, -50, 0)); sun.parm('light_intensity').set(1.5)\n" + STATE)
        before = houdini.value(STATE, "_state()")
        with tempfile.TemporaryDirectory() as folder:
            shot = self.capture((Path(folder) / "shot.png").as_posix(), False, [960, 960])
            self.assertIn("camera /obj/shotcam", shot["note"])
            self.assertIn("the scene's own lights (1)", shot["note"])
            self.assertNotIn("default key", shot["note"])
            for key in ("luminance_p5_p50_p95", "clipped_black", "clipped_white"):
                self.assertIn(key, shot["stats"])
            # The material set on the ground object, from /mat.
            red, green, blue = shot["stats"]["mean_rgb"]
            self.assertGreater(green, blue * 1.15, shot["stats"])
            self.assertEqual(houdini.value(STATE, "_state()"), before)

            # The pig alone: pink from the texture its own material reads.
            houdini.value("hou.node('/obj/ground').setDisplayFlag(False)", "1")
            alone = self.capture((Path(folder) / "pig.png").as_posix(), False, [960, 960])
            red, green, blue = alone["stats"]["mean_rgb"]
            self.assertGreater(red, green * 1.05, alone["stats"])

            # A white ground under a blue light turns blue.
            houdini.value("ground = hou.node('/obj/ground'); ground.setDisplayFlag(True)\n"
                          "ground.parm('shop_materialpath').set('')\n"
                          "hou.node('/obj/sun').parmTuple('light_color').set((0.1, 0.2, 1))", "1")
            tinted = self.capture((Path(folder) / "blue.png").as_posix(), False, [960, 960])
            red, green, blue = tinted["stats"]["mean_rgb"]
            self.assertGreater(blue, red * 1.5, tinted["stats"])

    def test_a_named_camera_wins_and_several_unnamed_fall_back(self):
        self.clear(
            "obj = hou.node('/obj')\n"
            "obj.createNode('geo', 'toy').createNode('testgeometry_rubbertoy')\n"
            "front = obj.createNode('cam', 'front'); front.parmTuple('t').set((0, 0.5, 4))\n"
            "top = obj.createNode('cam', 'top'); top.parmTuple('t').set((0, 5, 0))\n"
            "top.parmTuple('r').set((-90, 0, 0))\n")
        with tempfile.TemporaryDirectory() as folder:
            unnamed = self.capture((Path(folder) / "a.png").as_posix(), False)
            self.assertIn("three-quarter view", unnamed["note"])
            self.assertIn("default key and fill", unnamed["note"])
            reply = houdini.execute("viewport.set_viewport_camera", {"camera_path": "/obj/top"})
            self.assertEqual(reply.get("status"), "success", str(reply)[:300])
            named = self.capture((Path(folder) / "b.png").as_posix(), False)
            self.assertIn("camera /obj/top", named["note"])
            self.assertNotEqual(named["image_base64"], unnamed["image_base64"])

    def test_a_stage_s_own_camera_and_lights_are_used(self):
        usda = """#usda 1.0
(upAxis = "Y")
def Xform "world" {
    def Sphere "ball" {
        double radius = 1
    }
    def Mesh "ground" {
        point3f[] points = [(-8,-1,-8),(8,-1,-8),(8,-1,8),(-8,-1,8)]
        int[] faceVertexCounts = [4]
        int[] faceVertexIndices = [0,3,2,1]
    }
}
def DistantLight "sun" {
    color3f inputs:color = (%s)
    float inputs:intensity = 2
    float3 xformOp:rotateXYZ = (-45, 30, 0)
    uniform token[] xformOpOrder = ["xformOp:rotateXYZ"]
}
def Camera "cam" {
    float focalLength = 35
    float horizontalAperture = 20.955
    float verticalAperture = 20.955
    double3 xformOp:translate = (0, 0.5, 7)
    uniform token[] xformOpOrder = ["xformOp:translate"]
}\n"""
        with tempfile.TemporaryDirectory() as folder:
            means = {}
            for name, colour in (("red", "1, 0.05, 0.05"), ("blue", "0.05, 0.1, 1")):
                file = (Path(folder) / f"{name}.usda")
                file.write_text(usda % colour, encoding="utf-8")
                self.clear("layer = hou.node('/stage').createNode('sublayer')\n"
                           f"layer.parm('filepath1').set({file.as_posix()!r})\n"
                           "layer.setDisplayFlag(True)\n" + STATE)
                before = houdini.value(STATE, "_state()")
                data = self.capture((Path(folder) / f"{name}.png").as_posix(), False, [960, 960])
                self.assertEqual(houdini.value(STATE, "_state()"), before)
                self.assertIn("camera /cam", data["note"])
                self.assertIn("the scene's own lights (1)", data["note"])
                self.assertIn("base colour", data["note"])
                means[name] = data["stats"]["mean_rgb"]
            self.assertGreater(means["red"][0], means["red"][2] * 1.5, means)
            self.assertGreater(means["blue"][2], means["blue"][0] * 1.5, means)

    def test_nothing_displayed_is_a_clear_error(self):
        houdini.value("from houdini_copilot import guard\n"
                      "with guard.trusted():\n    hou.hipFile.clear(suppress_save_prompt=True)\n")
        with tempfile.TemporaryDirectory() as folder:
            reply = houdini.execute("viewport.capture_screenshot",
                                    {"output_path": f"{folder}/empty.png"}, timeout=60)
        self.assertNotEqual(reply.get("status"), "success")
        self.assertIn("Nothing is displayed", str(reply))


if __name__ == "__main__":
    unittest.main()
