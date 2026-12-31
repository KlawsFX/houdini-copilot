"""capture_screenshot in a real Houdini without a window: several captures in a
row work, show the scene, and leave it exactly as it was. Not part of
`unittest discover` (it uses a Houdini licence; each capture starts a short
child hython).

    .venv/Scripts/python.exe tests/real_capture.py -v
"""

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
            hash(hou.node('/obj').asCode(recurse=True)), hash(hou.node('/stage').asCode(recurse=True))]
"""

# How varied the picture is: a flat colour has one value per channel.
PIXELS = """
from PIL import Image, ImageStat
with Image.open({path!r}) as _im:
    _im = _im.convert('RGB')
    _stat = ImageStat.Stat(_im)
    _pixels = [_im.size, [round(v, 1) for v in _stat.stddev], len(set(_im.getdata()))]
"""

# A stage as a render sees it: bound materials, a cube with only a display
# colour, a spot light, a camera, and two cubes a render leaves out.
STAGE = """#usda 1.0
(
    upAxis = "Y"
)

def Xform "world"
{
    def Sphere "ball" (
        prepend apiSchemas = ["MaterialBindingAPI"]
    )
    {
        double radius = 1
        color3f[] primvars:displayColor = [(0, 0, 1)]
        rel material:binding = </mats/red>
    }

    def Mesh "ground" (
        prepend apiSchemas = ["MaterialBindingAPI"]
    )
    {
        point3f[] points = [(-8, -1, -8), (8, -1, -8), (8, -1, 8), (-8, -1, 8)]
        int[] faceVertexCounts = [4]
        int[] faceVertexIndices = [0, 3, 2, 1]
        rel material:binding = </mats/green>
    }

    def Cube "tinted"
    {
        double size = 1
        color3f[] primvars:displayColor = [(0.1, 0.2, 1)]
        double3 xformOp:translate = (2.5, -0.5, 0)
        uniform token[] xformOpOrder = ["xformOp:translate"]
    }

    # left out
    def Cube "hidden"
    {
        double size = 3
        token visibility = "invisible"
        double3 xformOp:translate = (-3, 0.5, 0)
        uniform token[] xformOpOrder = ["xformOp:translate"]
    }

    def Cube "stand_in"
    {
        double size = 3
        uniform token purpose = "proxy"
        double3 xformOp:translate = (0, 0.5, -4)
        uniform token[] xformOpOrder = ["xformOp:translate"]
    }
    # rendered again
}

def Scope "mats"
{
    def Material "red"
    {
        token outputs:surface.connect = </mats/red/surface.outputs:surface>

        def Shader "surface"
        {
            uniform token info:id = "UsdPreviewSurface"
            color3f inputs:diffuseColor = (0.9, 0.05, 0.05)
            token outputs:surface
        }
    }

    def Material "green"
    {
        token outputs:surface.connect = </mats/green/surface.outputs:surface>

        def Shader "surface"
        {
            uniform token info:id = "UsdPreviewSurface"
            color3f inputs:diffuseColor = (0.05, 0.6, 0.05)
            token outputs:surface
        }
    }
}

def SphereLight "spot" (
    prepend apiSchemas = ["ShapingAPI"]
)
{
    float inputs:intensity = 200
    bool inputs:normalize = 1
    float inputs:radius = 0.1
    float inputs:shaping:cone:angle = 20
    float inputs:shaping:cone:softness = 0.2
    double3 xformOp:translate = (0, 6, 0)
    float3 xformOp:rotateXYZ = (-90, 0, 0)
    uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:rotateXYZ"]
}

def Camera "cam"
{
    float focalLength = 30
    float horizontalAperture = 20.955
    float verticalAperture = 11.787
    double3 xformOp:translate = (0, 3, 12)
    float3 xformOp:rotateXYZ = (-12, 0, 0)
    uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:rotateXYZ"]
}
"""

# One prototype cube, instanced three times in a row.
INSTANCES = """#usda 1.0
(
    upAxis = "Y"
)

def Xform "world"
{
    def PointInstancer "scatter"
    {
        point3f[] positions = [(-3, 0, 0), (0, 0, 0), (3, 0, 0)]
        int[] protoIndices = [0, 0, 0]
        rel prototypes = </world/scatter/protos/block>

        def Scope "protos"
        {
            def Cube "block"
            {
                double size = 2
            }
        }
    }
}

def Camera "cam"
{
    float focalLength = 30
    float horizontalAperture = 20.955
    float verticalAperture = 11.787
    double3 xformOp:translate = (0, 0, 12)
    uniform token[] xformOpOrder = ["xformOp:translate"]
}
"""

# How many pixels are clearly blue.
BLUE = """
from PIL import Image
with Image.open({path!r}) as _im:
    _blue = sum(1 for r, g, b in _im.convert('RGB').getdata()
                if b > 60 and b > 2 * r and b > 2 * g)
"""


def setUpModule():
    global houdini
    if headless.find_hython() is None:
        raise unittest.SkipTest("hython not found")
    houdini = headless.Houdini().__enter__()


def tearDownModule():
    if houdini is not None:
        houdini.__exit__(None, None, None)


class HeadlessCapture(unittest.TestCase):
    def capture(self, path: str, look: bool, expect_size=(960, 540), plain=False) -> dict:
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
        if not plain:           # a few flat faces have few colours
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
        # Everything sits 20 m from the origin and the camera hangs under a
        # turned null: a camera placed by its own parameters alone would look
        # at nothing.
        self.clear(
            "obj = hou.node('/obj')\n"
            "green = hou.node('/mat').createNode('principledshader::2.0', 'green')\n"
            "green.parmTuple('basecolor').set((0.03, 0.6, 0.03))\n"
            # The pig head brings its own materials, kept inside the asset.
            "pig = obj.createNode('geo', 'pig'); pig.createNode('testgeometry_pighead')\n"
            "pig.parmTuple('t').set((20, 1, 0))\n"
            "ground = obj.createNode('geo', 'ground'); ground.parm('tx').set(20)\n"
            "ground.createNode('grid').parmTuple('size').set((12, 12))\n"
            "ground.parm('shop_materialpath').set(green.path())\n"
            "rig = obj.createNode('null', 'rig'); rig.parm('tx').set(20); rig.parm('ry').set(35)\n"
            "cam = obj.createNode('cam', 'shotcam'); cam.setInput(0, rig)\n"
            "cam.parmTuple('t').set((0, 1.2, 4)); cam.parmTuple('res').set((1000, 1000))\n"
            "sun = obj.createNode('hlight', 'sun'); sun.parm('light_type').set('distant')\n"
            "sun.parmTuple('r').set((-40, -50, 0))\n"
            # Driven by another node, which the render never sees.
            "sun.parm('light_intensity').setExpression(\"ch('/obj/rig/ry') / 35 * 1.5\")\n" + STATE)
        before = houdini.value(STATE, "_state()")
        with tempfile.TemporaryDirectory() as folder:
            shot = self.capture((Path(folder) / "shot.png").as_posix(), False, [960, 960])
            self.assertIn("geometry objects displayed in /obj", shot["note"])
            self.assertIn("camera /obj/shotcam", shot["note"])
            self.assertIn("the scene's own lights (1)", shot["note"])
            self.assertNotIn("default key", shot["note"])
            self.assertIn("no bounced light", shot["note"])
            stats = shot["stats"]
            # The camera is where the null puts it: the ground fills the frame's lower part.
            self.assertGreater(stats["covered"], 0.3, stats)
            # The light's driven intensity arrived: lit, not black.
            self.assertGreater(stats["luminance_p5_p50_p95"][2], 0.2, stats)
            # The material set on the ground object, from /mat.
            red, green, blue = stats["mean_rgb"]
            self.assertGreater(green, blue * 1.5, stats)
            self.assertEqual(houdini.value(STATE, "_state()"), before)

            # The pig alone: pink from the texture its own material reads.
            # The numbers leave the backdrop out, so they are the pig's.
            houdini.value("hou.node('/obj/ground').setDisplayFlag(False)", "1")
            alone = self.capture((Path(folder) / "pig.png").as_posix(), False, [960, 960])
            stats = alone["stats"]
            self.assertGreater(stats["covered"], 0.02, stats)
            self.assertLess(stats["covered"], shot["stats"]["covered"], stats)
            red, green, blue = stats["mean_rgb"]
            self.assertGreater(red, green * 1.5, stats)

            # A white ground under a blue light turns blue.
            houdini.value("ground = hou.node('/obj/ground'); ground.setDisplayFlag(True)\n"
                          "ground.parm('shop_materialpath').set('')\n"
                          "hou.node('/obj/sun').parmTuple('light_color').set((0.1, 0.2, 1))", "1")
            tinted = self.capture((Path(folder) / "blue.png").as_posix(), False, [960, 960])
            red, green, blue = tinted["stats"]["mean_rgb"]
            self.assertGreater(blue, red * 1.5, tinted["stats"])

    def test_a_named_camera_wins_and_several_unnamed_fall_back(self):
        # A red ball on the left, a blue one on the right, a camera on each.
        self.clear(
            "obj = hou.node('/obj')\n"
            "for name, x, colour in (('red', -10, (0.9, 0.02, 0.02)), ('blue', 10, (0.02, 0.05, 0.9))):\n"
            "    shader = hou.node('/mat').createNode('principledshader::2.0', name)\n"
            "    shader.parmTuple('basecolor').set(colour)\n"
            "    ball = obj.createNode('geo', name + '_ball'); ball.parm('tx').set(x)\n"
            "    ball.createNode('sphere').parm('type').set('polymesh')\n"
            "    ball.parm('shop_materialpath').set(shader.path())\n"
            "    cam = obj.createNode('cam', name + '_cam'); cam.parmTuple('t').set((x, 0, 5))\n")
        with tempfile.TemporaryDirectory() as folder:
            unnamed = self.capture((Path(folder) / "a.png").as_posix(), False)
            self.assertIn("three-quarter view", unnamed["note"])
            self.assertIn("default key and fill", unnamed["note"])
            for name, strong, weak in (("red", 0, 2), ("blue", 2, 0)):
                reply = houdini.execute("viewport.set_viewport_camera",
                                        {"camera_path": f"/obj/{name}_cam"})
                self.assertEqual(reply.get("status"), "success", str(reply)[:300])
                named = self.capture((Path(folder) / f"{name}.png").as_posix(), False)
                self.assertIn(f"camera /obj/{name}_cam", named["note"])
                mean = named["stats"]["mean_rgb"]
                self.assertGreater(mean[strong], mean[weak] * 2, named["stats"])
            # A path that is no camera is refused, and the last choice stands.
            for wrong in ("/obj/no_such_camera", "/obj/red_ball"):
                reply = houdini.execute("viewport.set_viewport_camera", {"camera_path": wrong})
                self.assertNotEqual(reply.get("status"), "success", str(reply)[:300])
                self.assertIn("No camera at", str(reply))
            again = self.capture((Path(folder) / "again.png").as_posix(), False)
            self.assertIn("camera /obj/blue_cam", again["note"])

    def test_a_stage_shows_what_a_render_would(self):
        with tempfile.TemporaryDirectory() as folder:
            shots = {}
            for name in ("full", "bare"):
                text = STAGE
                if name == "bare":      # without the prims a render leaves out
                    text = STAGE.split("# left out")[0] + STAGE.split("# rendered again")[1]
                file = Path(folder) / f"{name}.usda"
                file.write_text(text, encoding="utf-8")
                self.clear(
                    # Geometry in /obj as well: the stage is still what is drawn.
                    ("hou.node('/obj').createNode('geo', 'left_over').createNode('box')\n"
                     if name == "full" else "")
                    + "layer = hou.node('/stage').createNode('sublayer')\n"
                    f"layer.parm('filepath1').set({file.as_posix()!r})\n"
                    "layer.setDisplayFlag(True)\n" + STATE)
                before = houdini.value(STATE, "_state()")
                shots[name] = self.capture((Path(folder) / f"{name}.png").as_posix(), False)
                self.assertEqual(houdini.value(STATE, "_state()"), before)
            full, bare = shots["full"], shots["bare"]
            for data in (full, bare):
                self.assertIn("USD stage", data["note"])
                self.assertIn("camera /cam", data["note"])
                self.assertIn("the scene's own lights (1)", data["note"])
                self.assertIn("2 of 2 gave a colour", data["note"])
            self.assertIn("/obj are not drawn", full["note"])
            self.assertNotIn("/obj are not drawn", bare["note"])
            stats = full["stats"]
            # The bound materials: a green ground and a red ball (whose own blue
            # display colour gives way to its material), and the cube with no
            # material keeps its blue without taking theirs away.
            red, green, blue = stats["mean_rgb"]
            self.assertGreater(green, red * 1.5, stats)
            self.assertGreater(red, blue * 1.5, stats)
            # The blue cube is in the picture, on its lit faces at least.
            self.assertGreater(houdini.value(BLUE.format(path=full["output_path"]), "_blue"), 300)
            # A spot: the ground outside its cone is unlit.
            self.assertGreater(stats["clipped_black"], 0.3, stats)
            self.assertGreater(stats["luminance_p5_p50_p95"][2], 0.2, stats)
            # The hidden cube, the proxy cube and the box in /obj change nothing.
            self.assertAlmostEqual(stats["covered"], bare["stats"]["covered"], delta=0.004)
            for one, other in zip(stats["mean_rgb"], bare["stats"]["mean_rgb"]):
                self.assertAlmostEqual(one, other, delta=0.01)

            # A stage camera is named by its prim path; anything else is refused.
            reply = houdini.execute("viewport.set_viewport_camera", {"camera_path": "/cam"})
            self.assertEqual(reply.get("status"), "success", str(reply)[:300])
            reply = houdini.execute("viewport.set_viewport_camera", {"camera_path": "/world/ball"})
            self.assertNotEqual(reply.get("status"), "success", str(reply)[:300])

    def test_which_network_is_drawn(self):
        # A stage with lights only draws nothing: /obj is shown.
        self.clear(
            "ball = hou.node('/obj').createNode('geo', 'ball')\n"
            "ball.createNode('sphere').parm('type').set('polymesh')\n"
            "light = hou.node('/stage').createNode('light'); light.setDisplayFlag(True)\n")
        with tempfile.TemporaryDirectory() as folder:
            data = self.capture((Path(folder) / "lights.png").as_posix(), False)
            self.assertIn("geometry objects displayed in /obj", data["note"])

            # A stage with geometry wins, until an /obj camera is named.
            file = Path(folder) / "stage.usda"
            file.write_text(STAGE, encoding="utf-8")
            self.clear(
                "obj = hou.node('/obj')\n"
                "ball = obj.createNode('geo', 'ball')\n"
                "ball.createNode('sphere').parm('type').set('polymesh')\n"
                "cam = obj.createNode('cam', 'objcam'); cam.parmTuple('t').set((0, 0, 5))\n"
                "layer = hou.node('/stage').createNode('sublayer')\n"
                f"layer.parm('filepath1').set({file.as_posix()!r})\n"
                "layer.setDisplayFlag(True)\n")
            staged = self.capture((Path(folder) / "staged.png").as_posix(), False)
            self.assertIn("USD stage", staged["note"])
            self.assertIn("camera /cam", staged["note"])
            reply = houdini.execute("viewport.set_viewport_camera", {"camera_path": "/obj/objcam"})
            self.assertEqual(reply.get("status"), "success", str(reply)[:300])
            modelled = self.capture((Path(folder) / "modelled.png").as_posix(), False)
            self.assertIn("geometry objects displayed in /obj", modelled["note"])
            self.assertIn("camera /obj/objcam", modelled["note"])
            self.assertIn("the stage is not drawn", modelled["note"])
            # The white ball alone: no green ground, no red ball.
            red, green, blue = modelled["stats"]["mean_rgb"]
            self.assertAlmostEqual(red, green, delta=0.02)

    def test_a_stage_s_instances_are_drawn(self):
        # Three cubes from one prototype, against the same stage with one.
        with tempfile.TemporaryDirectory() as folder:
            covered = {}
            for name, text in (("three", INSTANCES), ("one", INSTANCES.replace(
                    "[(-3, 0, 0), (0, 0, 0), (3, 0, 0)]", "[(0, 0, 0)]").replace(
                    "[0, 0, 0]", "[0]"))):
                file = Path(folder) / f"{name}.usda"
                file.write_text(text, encoding="utf-8")
                self.clear("layer = hou.node('/stage').createNode('sublayer')\n"
                           f"layer.parm('filepath1').set({file.as_posix()!r})\n"
                           "layer.setDisplayFlag(True)\n")
                data = self.capture((Path(folder) / f"{name}.png").as_posix(), False,
                                    plain=True)
                self.assertIn("camera /cam", data["note"])
                covered[name] = data["stats"]["covered"]
            self.assertGreater(covered["one"], 0.002, covered)
            self.assertGreater(covered["three"], covered["one"] * 2.5, covered)
            self.assertLess(covered["three"], covered["one"] * 3.5, covered)

    def test_nothing_displayed_is_a_clear_error(self):
        # A null's control shape and a camera are not scenery.
        self.clear("hou.node('/obj').createNode('null', 'control')\n"
                   "hou.node('/obj').createNode('cam', 'cam1')\n")
        with tempfile.TemporaryDirectory() as folder:
            reply = houdini.execute("viewport.capture_screenshot",
                                    {"output_path": f"{folder}/empty.png"}, timeout=60)
        self.assertNotEqual(reply.get("status"), "success")
        self.assertIn("Nothing is displayed", str(reply))

    def test_a_light_set_in_kelvin_is_drawn_in_that_colour(self):
        self.clear("stage = hou.node('/stage')\n"
              "wall = stage.createNode('cube', 'wall'); wall.parm('primpath').set('/world/wall')\n"
              "wall.parm('size').set(1); wall.parmTuple('s').set((6, 6, 0.1))\n"
              "lamp = stage.createNode('distantlight', 'lamp'); lamp.setInput(0, wall)\n"
              "lamp.parm('primpath').set('/lights/lamp')\n"
              "lamp.parm('xn__inputsenableColorTemperature_omb').set(1)\n"
              "lamp.parm('xn__inputscolorTemperature_wcb').set(2500)\n"
              "cam = stage.createNode('camera', 'cam'); cam.setInput(0, lamp)\n"
              "cam.parm('primpath').set('/cameras/cam'); cam.parmTuple('t').set((0, 0, 8))\n"
              "cam.setDisplayFlag(True)\n")
        with tempfile.TemporaryDirectory() as folder:
            reply = houdini.execute("viewport.capture_screenshot",
                                    {"output_path": f"{folder}/warm.png", "look": True}, timeout=150)
        self.assertEqual(reply.get("status"), "success", str(reply)[:600])
        red, green, blue = reply["data"]["stats"]["mean_rgb"]
        self.assertGreater(red, green * 1.15)
        self.assertGreater(green, blue * 1.3)


if __name__ == "__main__":
    unittest.main()
