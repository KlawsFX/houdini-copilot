"""setup_look_rig against a real, windowless Houdini: the camera it places
sees the subject with the lens the shot calls for, the key light comes from
the side it says, what the scene already has is kept, a second call replaces
the first, and a capture through the rig is exposed. Needs hython.

    .venv/Scripts/python.exe tests/real_look.py
"""

from __future__ import annotations

import math
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import headless  # noqa: E402
import look_corpus  # noqa: E402

houdini: headless.Houdini | None = None

CLEAR = ("from houdini_copilot import guard\n"
         "from houdini_copilot_bridge import headless_capture\n"
         "headless_capture.chosen_camera = ''\n"
         "with guard.trusted():\n    hou.hipFile.clear(suppress_save_prompt=True)\n")

# Measured on the scene, not read back from the tool's reply.
OBJ = """
import math
def _cam():
    return hou.node('/obj/look_cam')
def _forward(node):
    m = node.worldTransform()
    return (hou.Vector3(0, 0, -1) * m - hou.Vector3(0, 0, 0) * m).normalized()
def _where(node):
    return node.worldTransform().extractTranslates()
def _box(path):
    n = hou.node(path); b = n.displayNode().geometry().boundingBox(); m = n.worldTransform()
    pts = [hou.Vector3(x, y, z) * m for x in (b.minvec()[0], b.maxvec()[0])
           for y in (b.minvec()[1], b.maxvec()[1]) for z in (b.minvec()[2], b.maxvec()[2])]
    return [min(p[i] for p in pts) for i in range(3)], [max(p[i] for p in pts) for i in range(3)]
def _in_view(path):
    lo, hi = _box(path); c = _cam(); inv = c.worldTransform().inverted()
    half_w = c.evalParm('aperture') / (2.0 * c.evalParm('focal'))
    half_h = half_w * c.evalParm('resy') / float(c.evalParm('resx'))
    worst = 0.0
    for x in (lo[0], hi[0]):
        for y in (lo[1], hi[1]):
            for z in (lo[2], hi[2]):
                p = hou.Vector3(x, y, z) * inv
                if -p[2] <= 0:
                    return 99.0
                worst = max(worst, abs(p[0] / -p[2]) / half_w, abs(p[1] / -p[2]) / half_h)
    return worst
def _centre_distance(path):
    lo, hi = _box(path)
    return (_where(_cam()) - hou.Vector3([(lo[i] + hi[i]) / 2 for i in range(3)])).length()
def _off_axis(light):
    a, b = _forward(hou.node(light)), _forward(_cam())
    return math.degrees(math.acos((a[0] * b[0] + a[2] * b[2]) / (math.hypot(a[0], a[2]) * math.hypot(b[0], b[2]))))
def _elevation(light):
    return math.degrees(math.asin(-_forward(hou.node(light))[1]))
def _errors():
    return [n.path() for n in hou.node('/').allSubChildren(recurse_in_locked_nodes=False) if n.errors()]
def _rig(net):
    return sorted(n.name() for n in hou.node(net).children() if n.name().startswith('look_'))
def _inside(path, lo, hi):
    p = _where(hou.node(path))
    return all(lo[i] < p[i] < hi[i] for i in range(3))
def _across(vector):
    # Where a direction points across the picture: negative is the camera's left.
    return hou.Vector3(vector).multiplyAsDir(_cam().worldTransform().inverted())[0]
def _from_sun(light):
    return _across(-_forward(hou.node(light)))
def _from_lamp(light, subject):
    lo, hi = _box(subject)
    return _across(_where(hou.node(light)) - hou.Vector3([(lo[i] + hi[i]) / 2 for i in range(3)]))
"""

STAGE = OBJ + """
from pxr import Usd, UsdGeom, UsdLux, UsdRender, Gf
def _stg():
    return hou.node('/stage').displayNode().stage()
def _xf(path):
    return UsdGeom.Xformable(_stg().GetPrimAtPath(path)).ComputeLocalToWorldTransform(Usd.TimeCode(hou.frame()))
def _dir(path):
    v = _xf(path).TransformDir(Gf.Vec3d(0, 0, -1)); return v / v.GetLength()
def _attr(path, name):
    return _stg().GetPrimAtPath(path).GetAttribute(name).Get(Usd.TimeCode(hou.frame()))
def _sun():
    return next(str(p.GetPath()) for p in _stg().Traverse() if p.GetTypeName() == 'DistantLight')
def _usd_off_axis():
    a, b = _dir(_sun()), _dir('/cameras/look_cam')
    return math.degrees(math.acos((a[0] * b[0] + a[2] * b[2]) / (math.hypot(a[0], a[2]) * math.hypot(b[0], b[2]))))
def _usd_elevation():
    return math.degrees(math.asin(-_dir(_sun())[1]))
def _usd_cam():
    return list(_xf('/cameras/look_cam').ExtractTranslation())
def _usd_range(path):
    cache = UsdGeom.BBoxCache(Usd.TimeCode(hou.frame()), [UsdGeom.Tokens.default_])
    return cache.ComputeWorldBound(_stg().GetPrimAtPath(path)).ComputeAlignedRange()
def _usd_distance(path):
    return (_xf('/cameras/look_cam').ExtractTranslation() - _usd_range(path).GetMidpoint()).GetLength()
def _usd_in_view(path):
    box = _usd_range(path); inv = _xf('/cameras/look_cam').GetInverse()
    half_w = _attr('/cameras/look_cam', 'horizontalAperture') / (2.0 * _attr('/cameras/look_cam', 'focalLength'))
    half_h = half_w * 9.0 / 16.0
    worst = 0.0
    for i in range(8):
        p = inv.Transform(box.GetCorner(i))
        if -p[2] <= 0:
            return 99.0
        worst = max(worst, abs(p[0] / -p[2]) / half_w, abs(p[1] / -p[2]) / half_h)
    return worst
def _fog_holds(paths):
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])
    points = [_xf('/cameras/look_cam').ExtractTranslation()]
    for path in paths:
        box = _usd_range(path); points += [box.GetCorner(i) for i in range(8)]
    for prim in _stg().Traverse():
        if prim.GetAttribute('primvars:karma:object:volumeuniformdensity'):
            box = cache.ComputeWorldBound(prim).ComputeAlignedRange()
            if all(all(box.GetMin()[i] <= pt[i] <= box.GetMax()[i] for i in range(3)) for pt in points):
                return True
    return False
def _usd_from_sun():
    return _xf('/cameras/look_cam').GetInverse().TransformDir(-_dir(_sun()))[0]
def _lights():
    return sorted(str(p.GetPath()) for p in _stg().Traverse() if p.HasAPI(UsdLux.LightAPI))
def _settings():
    return sorted(str(p.GetPath()) for p in _stg().Traverse() if p.IsA(UsdRender.Settings))
"""

HERO = ("stage = hou.node('/stage')\n"
        "ground = stage.createNode('cube', 'ground'); ground.parm('primpath').set('/world/ground')\n"
        "ground.parm('size').set(1); ground.parmTuple('s').set((60, 0.2, 60)); ground.parm('ty').set(-0.1)\n"
        "hero = stage.createNode('sphere', 'hero'); hero.setInput(0, ground)\n"
        "hero.parm('primpath').set('/world/hero'); hero.parm('radius').set(1); hero.parm('ty').set(1)\n"
        "hero.setDisplayFlag(True)\n")

TOWER = ("obj = hou.node('/obj')\n"
         "tower = obj.createNode('geo', 'tower'); tower.parm('ty').set(15)\n"
         "tower.createNode('box').parmTuple('size').set((8, 30, 8))\n"
         "obj.createNode('geo', 'ground').createNode('grid').parmTuple('size').set((400, 400))\n")

# A person 1.8 m tall on a floor, in a stage with its own units and up axis.
USDA = """#usda 1.0
(
    defaultPrim = "world"
    metersPerUnit = {unit}
    upAxis = "{up}"
)
def Xform "world"
{{
    def Cube "floor"
    {{
        double size = 1
        float3[] extent = [(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)]
        double3 xformOp:translate = {floor_at}
        float3 xformOp:scale = {floor_size}
        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]
    }}
    def Cube "person"
    {{
        double size = 1
        float3[] extent = [(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)]
        double3 xformOp:translate = {person_at}
        float3 xformOp:scale = {person_size}
        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]
    }}
}}
"""


# A person on a floor with three walls in front of them that no render shows
# (hidden, a guide, a class), and trees from an instancer whose prototype
# stands in the same place while its instances are far off.
UNSEEN = """#usda 1.0
(
    defaultPrim = "world"
    metersPerUnit = 1
    upAxis = "Y"
)
class Xform "template"
{
    def Cube "wall"
    {
        double size = 1
        float3[] extent = [(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)]
        double3 xformOp:translate = (0, 4, 2.2)
        float3 xformOp:scale = (14, 8, 0.3)
        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]
    }
}
def Xform "world"
{
    def Cube "floor"
    {
        double size = 1
        float3[] extent = [(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)]
        double3 xformOp:translate = (0, -0.1, 0)
        float3 xformOp:scale = (80, 0.2, 80)
        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]
    }
    def Cube "person"
    {
        double size = 1
        float3[] extent = [(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)]
        double3 xformOp:translate = (0, 0.9, 0)
        float3 xformOp:scale = (0.5, 1.8, 0.3)
        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]
    }
    def Cube "hidden_wall"
    {
        token visibility = "invisible"
        double size = 1
        float3[] extent = [(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)]
        double3 xformOp:translate = (0, 4, 2.5)
        float3 xformOp:scale = (14, 8, 0.3)
        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]
    }
    def Cube "guide_wall"
    {
        uniform token purpose = "guide"
        double size = 1
        float3[] extent = [(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)]
        double3 xformOp:translate = (0, 4, 2.8)
        float3 xformOp:scale = (14, 8, 0.3)
        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]
    }
    def PointInstancer "trees"
    {
        point3f[] positions = [(30, 0, -30), (33, 0, -30)]
        int[] protoIndices = [0, 0]
        rel prototypes = </world/trees/Prototypes/tree>
        float3[] extent = [(29, 0, -31), (34, 8, -29)]
        def Scope "Prototypes"
        {
            def Cube "tree"
            {
                double size = 1
                float3[] extent = [(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)]
                double3 xformOp:translate = (0, 4, 3.1)
                float3 xformOp:scale = (14, 8, 0.3)
                uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]
            }
        }
    }
}
"""

# Three houses that are instances of one, each with a lamp, and trees from a
# point instancer whose prototype sits at the origin.
STREET = """#usda 1.0
(
    defaultPrim = "world"
    metersPerUnit = 1
    upAxis = "Y"
)
class Xform "house"
{
    def Cube "walls"
    {
        double size = 1
        float3[] extent = [(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)]
        double3 xformOp:translate = (0, 3, 0)
        float3 xformOp:scale = (8, 6, 10)
        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]
    }
    def SphereLight "lamp"
    {
        float inputs:intensity = 40
        float inputs:radius = 0.1
        double3 xformOp:translate = (0, 3, 6)
        uniform token[] xformOpOrder = ["xformOp:translate"]
    }
}
def Xform "world"
{
    def Cube "ground"
    {
        double size = 1
        float3[] extent = [(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)]
        double3 xformOp:translate = (150, -0.1, 150)
        float3 xformOp:scale = (600, 0.2, 600)
        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]
    }
    def Xform "house0" (
        instanceable = true
        references = </house>
    )
    {
        double3 xformOp:translate = (0, 0, 0)
        uniform token[] xformOpOrder = ["xformOp:translate"]
    }
    def Xform "house1" (
        instanceable = true
        references = </house>
    )
    {
        double3 xformOp:translate = (30, 0, 0)
        uniform token[] xformOpOrder = ["xformOp:translate"]
    }
    def Xform "house2" (
        instanceable = true
        references = </house>
    )
    {
        double3 xformOp:translate = (60, 0, 0)
        uniform token[] xformOpOrder = ["xformOp:translate"]
    }
    def PointInstancer "trees"
    {
        point3f[] positions = [(300, 0, 300), (355, 0, 300), (300, 0, 355), (355, 0, 355), (327, 0, 327)]
        int[] protoIndices = [0, 0, 0, 0, 0]
        rel prototypes = </world/trees/Prototypes/tree>
        float3[] extent = [(299, 0, 299), (356, 12, 356)]
        def Scope "Prototypes"
        {
            def Cube "tree"
            {
                double size = 1
                float3[] extent = [(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)]
                double3 xformOp:translate = (0, 6, 0)
                float3 xformOp:scale = (2, 12, 2)
                uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]
            }
        }
    }
}
"""


# A person on a floor by a post from an instancer. The post's prototype has a
# wide roof in it, under a group that is hidden or not.
POSTS = """#usda 1.0
(
    defaultPrim = "world"
    metersPerUnit = 1
    upAxis = "Y"
)
def Xform "world"
{{
    def Cube "floor"
    {{
        double size = 1
        float3[] extent = [(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)]
        double3 xformOp:translate = (0, -0.1, 0)
        float3 xformOp:scale = (40, 0.2, 40)
        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]
    }}
    def Cube "person"
    {{
        double size = 1
        float3[] extent = [(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)]
        double3 xformOp:translate = (0, 0.9, 0)
        float3 xformOp:scale = (0.5, 1.8, 0.3)
        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]
    }}
    def PointInstancer "posts"
    {{
        point3f[] positions = [(3, 0, -2)]
        int[] protoIndices = [0]
        rel prototypes = </world/posts/Prototypes/post>
        def Scope "Prototypes"
        {{
            def Xform "post"
            {{
                def Cube "shaft"
                {{
                    double size = 1
                    float3[] extent = [(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)]
                    double3 xformOp:translate = (0, 1.5, 0)
                    float3 xformOp:scale = (0.2, 3, 0.2)
                    uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]
                }}
                def Xform "proxy"
                {{
                    token visibility = "{seen}"
                    def Cube "roof"
                    {{
                        double size = 1
                        float3[] extent = [(-0.5, -0.5, -0.5), (0.5, 0.5, 0.5)]
                        double3 xformOp:translate = (-3, 3.2, 2)
                        float3 xformOp:scale = (30, 0.2, 30)
                        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]
                    }}
                }}
            }}
        }}
    }}
}}
"""


def setUpModule():
    global houdini
    if headless.find_hython() is None:
        raise unittest.SkipTest("hython not found")
    houdini = headless.Houdini().__enter__()


def tearDownModule():
    if houdini is not None:
        houdini.__exit__(None, None, None)


class LookRig(unittest.TestCase):
    def rig(self, **args) -> dict:
        reply = houdini.execute("workflow.setup_look_rig", args, timeout=120)
        self.assertEqual(reply.get("status"), "success", str(reply)[:900])
        return reply["data"]

    def refused(self, text: str, **args) -> None:
        reply = houdini.execute("workflow.setup_look_rig", args, timeout=60)
        self.assertNotEqual(reply.get("status"), "success", args)
        self.assertIn(text, str(reply))

    def capture(self, folder: str, name: str) -> dict:
        reply = houdini.execute("viewport.capture_screenshot",
                                {"output_path": f"{folder}/{name}.png", "look": True}, timeout=150)
        self.assertEqual(reply.get("status"), "success", str(reply)[:600])
        return reply["data"]

    def test_a_tower_is_shot_from_the_ground_looking_up(self):
        houdini.value(CLEAR + TOWER)
        data = self.rig(subject="/obj/tower")
        self.assertEqual((data["context"], data["shot"], data["ground_added"]),
                         ("obj", "huge", False))
        self.assertEqual(houdini.value(OBJ, "_errors()"), [])
        self.assertEqual(houdini.value(OBJ, "_rig('/obj')"), ["look_cam", "look_sky", "look_sun"])
        # A photographer on the ground: wide lens, at standing height.
        lens = houdini.value(OBJ, "36.0 * _cam().evalParm('focal') / _cam().evalParm('aperture')")
        self.assertTrue(22 <= lens <= 38, lens)
        self.assertTrue(0.9 <= houdini.value(OBJ, "_where(_cam())[1]") <= 1.8)
        self.assertAlmostEqual(data["camera"]["height_above_ground_m"], 1.4, delta=0.01)
        # All of the tower is in frame, and fills most of it.
        fills = houdini.value(OBJ, "_in_view('/obj/tower')")
        self.assertTrue(0.8 <= fills <= 0.93, fills)
        self.assertAlmostEqual(fills, data["camera"]["subject_fills_frame"], delta=0.02)
        # Focus is the measured distance.
        distance = houdini.value(OBJ, "_centre_distance('/obj/tower')")
        self.assertAlmostEqual(houdini.value(OBJ, "_cam().evalParm('focus')"), distance,
                               delta=0.01 * distance)
        # The planes hold the ground at the camera's feet and the far end of it.
        self.assertLessEqual(houdini.value(OBJ, "_cam().evalParm('near')"), 0.7 + 1e-6)
        self.assertGreater(houdini.value(OBJ, "_cam().evalParm('far')"), 400.0)
        # The sun lights the side the camera sees, from the side the reply says.
        off_axis = houdini.value(OBJ, "_off_axis('/obj/look_sun')")
        self.assertAlmostEqual(off_axis, data["key_light"]["angle_from_camera_deg"], delta=1.0)
        self.assertTrue(30.0 <= off_axis <= 80.0, off_axis)
        self.assertAlmostEqual(houdini.value(OBJ, "_elevation('/obj/look_sun')"),
                               data["key_light"]["altitude_deg"], delta=1.0)
        # From the left of the picture, across the face the camera mostly sees (+Z).
        self.assertEqual(data["key_light"]["side_of_picture"], "left")
        self.assertLess(houdini.value(OBJ, "_from_sun('/obj/look_sun')"), -0.3)
        lit = houdini.value(OBJ, "list(-_forward(hou.node('/obj/look_sun')))")
        self.assertGreater(lit[2], 0.6)                         # the front is lit
        self.assertLess(lit[0], 0.0)                            # the side falls into shadow
        self.assertEqual(houdini.value(OBJ, "_cam().evalParm('fstop')"), data["camera"]["fstop"])
        self.assertGreaterEqual(data["camera"]["fstop"], 8.0)   # a building is sharp all through
        self.assertEqual([light["kind"] for light in data["lights"]], ["sun", "sky"])
        self.assertAlmostEqual(
            data["lights"][0]["intensity"],
            houdini.value(OBJ, "hou.node('/obj/look_sun').evalParm('light_intensity')"), delta=1e-3)
        # The other side, and a second call replaces the rig.
        other = self.rig(subject="/obj/tower", sun_side="right", lighting="midday")
        self.assertEqual(other["key_light"]["side_of_picture"], "right")
        self.assertGreater(houdini.value(OBJ, "_from_sun('/obj/look_sun')"), 0.2)
        # Left alone, the key comes from the left whichever side the camera
        # stands on: no side of the subject is taken for its front.
        self.assertEqual(self.rig(subject="/obj/tower", view_from=-25.0)["key_light"]
                         ["side_of_picture"], "left")
        self.assertLess(houdini.value(OBJ, "_from_sun('/obj/look_sun')"), -0.3)
        self.rig(subject="/obj/tower", sun_side="right", lighting="midday")
        self.assertEqual(houdini.value(OBJ, "_rig('/obj')"), ["look_cam", "look_sky", "look_sun"])
        self.assertAlmostEqual(houdini.value(OBJ, "_elevation('/obj/look_sun')"), 65.0, delta=1.0)
        with tempfile.TemporaryDirectory() as folder:
            shot = self.capture(folder, "tower")
        self.assertIn("camera /obj/look_cam", shot["note"])
        self.assertIn("the scene's own lights (2)", shot["note"])
        stats = shot["stats"]
        self.assertGreater(stats["covered"], 0.15, stats)
        self.assertGreater(stats["luminance_p5_p50_p95"][2], 0.3, stats)    # lit
        self.assertLess(stats["clipped_white"], 0.2, stats)                 # not blown out

    def test_with_no_subject_named_the_ground_is_not_the_subject(self):
        houdini.value(CLEAR + TOWER)
        data = self.rig()
        self.assertEqual((data["shot"], data["subject"]), ("huge", ["/obj/tower"]))
        self.assertIn("No subject was named", data["note"])
        self.assertTrue(0.8 <= houdini.value(OBJ, "_in_view('/obj/tower')") <= 0.93)
        named = self.rig(subject="/obj/tower")
        self.assertNotIn("No subject was named", named["note"])
        # On a stage too: the hero, not its 60 m floor.
        houdini.value(CLEAR + HERO)
        data = self.rig()
        self.assertEqual((data["shot"], data["subject"]), ("medium", ["/world/hero"]))
        self.assertIn("No subject was named", data["note"])

    def test_a_small_object_alone_gets_a_studio_and_a_ground(self):
        houdini.value(
            CLEAR + "cup = hou.node('/obj').createNode('geo', 'cup'); cup.parm('ty').set(0.15)\n"
            "tube = cup.createNode('tube'); tube.parm('type').set('poly'); tube.parm('cap').set(1)\n"
            "tube.parmTuple('rad').set((0.1, 0.1)); tube.parm('height').set(0.3)\n")
        data = self.rig(subject="/obj/cup")
        self.assertEqual((data["shot"], data["lighting"], data["ground_added"]),
                         ("product", "studio", True))
        self.assertEqual(houdini.value(OBJ, "_errors()"), [])
        self.assertEqual(houdini.value(OBJ, "_rig('/obj')"),
                         ["look_ambient", "look_cam", "look_fill", "look_ground", "look_key",
                          "look_rim"])
        lens = houdini.value(OBJ, "36.0 * _cam().evalParm('focal') / _cam().evalParm('aperture')")
        self.assertTrue(85 <= lens <= 100, lens)
        self.assertLess(houdini.value(OBJ, "_in_view('/obj/cup')"), 0.65)
        # The ground is under the cup, and the key is to one side of the lens.
        self.assertAlmostEqual(houdini.value(OBJ, "_box('/obj/look_ground')[1][1]"), 0.0, delta=1e-4)
        self.assertTrue(30 <= houdini.value(OBJ, "_off_axis('/obj/look_key')") <= 60)
        # Key from the left of the picture, fill from the right, rim behind on the fill's side.
        self.assertLess(houdini.value(OBJ, "_from_lamp('/obj/look_key', '/obj/cup')"), 0.0)
        self.assertGreater(houdini.value(OBJ, "_from_lamp('/obj/look_fill', '/obj/cup')"), 0.0)
        self.assertGreater(houdini.value(OBJ, "_from_lamp('/obj/look_rim', '/obj/cup')"), 0.0)
        self.assertIn("turn both on in the render node", data["depth_of_field_and_motion_blur"])
        with tempfile.TemporaryDirectory() as folder:
            shot = self.capture(folder, "cup")
        stats = shot["stats"]
        self.assertGreater(stats["luminance_p5_p50_p95"][2], 0.25, stats)
        self.assertLess(stats["clipped_white"], 0.2, stats)
        # Asked for no ground: none is made.
        data = self.rig(subject="/obj/cup", ground="no")
        self.assertFalse(data["ground_added"])
        self.assertNotIn("look_ground", houdini.value(OBJ, "_rig('/obj')"))

    def test_what_holds_the_subject_up_decides_the_ground(self):
        # A car on a platform has its ground; one high in the air gets none
        # and a camera level with it; two houses alone at the floor get one.
        houdini.value(
            CLEAR + "obj = hou.node('/obj')\n"
            "car = obj.createNode('geo', 'car'); car.parm('ty').set(0.7)\n"
            "car.createNode('box').parmTuple('size').set((1.8, 1.4, 4.4))\n"
            "deck = obj.createNode('geo', 'deck'); deck.parm('ty').set(-0.1)\n"
            "deck.createNode('box').parmTuple('size').set((10, 0.2, 10))\n")
        data = self.rig(subject="/obj/car")
        self.assertFalse(data["ground_added"])
        self.assertIn("a surface", data["subject_stands_on"])
        forced = self.rig(subject="/obj/car", ground="yes")
        self.assertTrue(forced["ground_added"])
        self.assertLess(houdini.value(OBJ, "_box('/obj/look_ground')[1][1]"), -1e-4)   # under the deck's top
        houdini.value("hou.node('/obj/car').parm('ty').set(2000.7)", "1")
        data = self.rig(subject="/obj/car")
        self.assertFalse(data["ground_added"])
        self.assertIn("it hangs", data["subject_stands_on"])
        self.assertIsNone(data["camera"]["height_above_ground_m"])
        self.assertGreater(houdini.value(OBJ, "_where(_cam())[1]"), 2000.0)
        houdini.value(
            CLEAR + "obj = hou.node('/obj')\n"
            "for i, x in enumerate((-35, 35)):\n"
            "    house = obj.createNode('geo', 'house%d' % i); house.parmTuple('t').set((x, 3, 0))\n"
            "    house.createNode('box').parmTuple('size').set((8, 6, 10))\n")
        data = self.rig()
        self.assertTrue(data["ground_added"])
        self.assertGreater(data["ground_size_m"], 150.0)
        # A boulder more than half in the ground stands on that ground: the
        # camera is above it, not under it, and no second ground is made.
        houdini.value(
            CLEAR + "obj = hou.node('/obj')\n"
            "rock = obj.createNode('geo', 'boulder'); rock.parm('ty').set(-0.4)\n"
            "ball = rock.createNode('sphere'); ball.parm('type').set('poly'); ball.parm('freq').set(8)\n"
            "ball.parmTuple('rad').set((2, 2, 2))\n"
            "obj.createNode('geo', 'ground').createNode('grid').parmTuple('size').set((400, 400))\n")
        data = self.rig(subject="/obj/boulder")
        self.assertFalse(data["ground_added"])
        self.assertIn("a surface", data["subject_stands_on"])
        self.assertNotIn("under cover", data["note"])
        height = houdini.value(OBJ, "_where(_cam())[1]")
        self.assertTrue(0.2 <= height <= 1.8, height)
        self.assertAlmostEqual(data["camera"]["height_above_ground_m"], height, delta=0.01)
        with tempfile.TemporaryDirectory() as folder:
            stats = self.capture(folder, "boulder")["stats"]
        self.assertGreater(stats["luminance_p5_p50_p95"][1], 0.15, stats)
        # With only its top half a metre showing it is the same, and what is
        # framed is the part above the ground.
        houdini.value("hou.node('/obj/boulder').parm('ty').set(-1.5)", "1")
        data = self.rig(subject="/obj/boulder")
        self.assertFalse(data["ground_added"])
        self.assertIn("a surface", data["subject_stands_on"])
        height = houdini.value(OBJ, "_where(_cam())[1]")
        self.assertTrue(0.2 <= height <= 1.8, height)
        self.assertAlmostEqual(data["camera"]["height_above_ground_m"], height, delta=0.01)
        self.assertGreater(data["camera"]["looks_at"][1], 0.0)
        self.assertLess(data["camera"]["distance_to_subject_m"], 12.0)
        # A hat is not ground: someone alone under one still gets a ground at their feet.
        houdini.value(
            CLEAR + "obj = hou.node('/obj')\n"
            "man = obj.createNode('geo', 'person'); man.parm('ty').set(0.9)\n"
            "man.createNode('box').parmTuple('size').set((0.5, 1.8, 0.3))\n"
            "hat = obj.createNode('geo', 'hat'); hat.parm('ty').set(1.72)\n"
            "hat.createNode('box').parmTuple('size').set((0.6, 0.04, 0.6))\n")
        data = self.rig(subject="/obj/person")
        self.assertTrue(data["ground_added"])
        self.assertAlmostEqual(houdini.value(OBJ, "_box('/obj/look_ground')[1][1]"), 0.0, delta=0.01)
        # A wide, low aircraft high over the land is in the air, not a terrain.
        houdini.value(
            CLEAR + "obj = hou.node('/obj')\n"
            "plane = obj.createNode('geo', 'aircraft'); plane.parm('ty').set(500)\n"
            "plane.createNode('box').parmTuple('size').set((30, 4, 35))\n"
            "obj.createNode('geo', 'land').createNode('grid').parmTuple('size').set((5000, 5000))\n")
        data = self.rig(subject="/obj/aircraft")
        self.assertIn("it hangs", data["subject_stands_on"])
        self.assertGreater(houdini.value(OBJ, "_where(_cam())[1]"), 490.0)
        self.assertGreater(houdini.value(OBJ, "_in_view('/obj/aircraft')"), 0.6)
        # A prop under one corner of a tower is not its floor.
        houdini.value(
            CLEAR + "obj = hou.node('/obj')\n"
            "tower = obj.createNode('geo', 'tower'); tower.parm('ty').set(15)\n"
            "tower.createNode('box').parmTuple('size').set((8, 30, 8))\n"
            "prop = obj.createNode('geo', 'prop'); prop.parmTuple('t').set((2, -0.5, 2))\n"
            "prop.createNode('box')\n")
        self.assertTrue(self.rig(subject="/obj/tower")["ground_added"])

    def test_land_with_hills_is_its_own_ground_and_a_dome_is_not_the_subject(self):
        hills = ("land = hou.node('/obj').createNode('geo', 'land')\n"
                 "grid = land.createNode('grid'); grid.parmTuple('size').set((1000, 1000))\n"
                 "grid.parm('rows').set(120); grid.parm('cols').set(120)\n"
                 "lift = land.createNode('attribwrangle'); lift.setInput(0, grid)\n"
                 "lift.parm('snippet').set('@P.y = 100 + 100 * sin(@P.x * 0.004) * cos(@P.z * 0.003);')\n"
                 "lift.setDisplayFlag(True); lift.setRenderFlag(True)\n")
        ground = "100 + 100 * math.sin(x * 0.004) * math.cos(z * 0.003)"
        houdini.value(CLEAR + hills)
        # Named and nothing more said, land is a thing like any other: framed
        # whole from outside, and the reply asks.
        data = self.rig(subject="/obj/land")
        self.assertEqual(data["shot"], "establishing")
        self.assertNotIn("itself", data["subject_stands_on"])
        self.assertIn('ground="subject"', data["note"])
        self.assertLessEqual(houdini.value(OBJ, "_in_view('/obj/land')"), 0.86)
        # Said to be the ground, it is stood on.
        data = self.rig(subject="/obj/land", ground="subject")
        self.assertEqual((data["shot"], data["ground_added"]), ("establishing", False))
        self.assertIn("itself", data["subject_stands_on"])
        self.assertNotIn('ground="subject"', data["note"])
        # The camera stands on the land, at eye height over the hill under it.
        for side in (25.0, 0.0, 90.0, 200.0):
            data = self.rig(subject="/obj/land", view_from=side, ground="subject")
            x, y, z = houdini.value(OBJ, "list(_where(_cam()))")
            self.assertTrue(abs(x) < 500 and abs(z) < 500, (side, x, z))
            self.assertGreater(math.hypot(x, z), 199.0, side)       # well out from its middle
            self.assertAlmostEqual(y, eval(ground) + 1.6, delta=1.0, msg=side)
            self.assertAlmostEqual(data["camera"]["height_above_ground_m"], 1.6, delta=0.01)
            self.assertNotIn("no ground under the camera", data["note"])
            self.assertIn("from a point on it", data["camera"]["frames"])
        self.assertLess(data.get("ground_size_m", 0), 1.0)
        # A small plot with steep hills is stood on when said to be land; a
        # hall of the same size, of which nothing is said, is framed.
        houdini.value(
            CLEAR + "land = hou.node('/obj').createNode('geo', 'land')\n"
            "grid = land.createNode('grid'); grid.parmTuple('size').set((120, 120))\n"
            "grid.parm('rows').set(60); grid.parm('cols').set(60)\n"
            "lift = land.createNode('attribwrangle'); lift.setInput(0, grid)\n"
            "lift.parm('snippet').set('@P.y = 15 + 15 * sin(@P.x * 0.04) * cos(@P.z * 0.03);')\n"
            "lift.setDisplayFlag(True); lift.setRenderFlag(True)\n")
        data = self.rig(subject="/obj/land", ground="subject")
        self.assertIn("itself", data["subject_stands_on"])
        self.assertFalse(data["ground_added"])
        houdini.value(
            CLEAR + "hall = hou.node('/obj').createNode('geo', 'hall'); hall.parm('ty').set(15)\n"
            "hall.createNode('box').parmTuple('size').set((120, 30, 120))\n")
        data = self.rig(subject="/obj/hall")
        self.assertNotIn("itself", data["subject_stands_on"])
        self.assertTrue(data["ground_added"])
        # A warehouse wide and low enough to be land, standing on a wider ground, is not.
        houdini.value(
            CLEAR + "obj = hou.node('/obj')\n"
            "shed = obj.createNode('geo', 'warehouse'); shed.parm('ty').set(4)\n"
            "shed.createNode('box').parmTuple('size').set((60, 8, 60))\n"
            "obj.createNode('geo', 'ground').createNode('grid').parmTuple('size').set((600, 600))\n")
        data = self.rig(subject="/obj/warehouse")
        self.assertIn("a surface", data["subject_stands_on"])
        self.assertAlmostEqual(houdini.value(OBJ, "_where(_cam())[1]"), 1.6, delta=0.01)
        self.assertLessEqual(houdini.value(OBJ, "_in_view('/obj/warehouse')"), 0.86)
        # A row of houses in one mesh is not land either: what hides it is seen.
        houdini.value(
            CLEAR + "obj = hou.node('/obj')\n"
            "row = obj.createNode('geo', 'village'); merge = row.createNode('merge')\n"
            "for i, x in enumerate((-30, 0, 30)):\n"
            "    box = row.createNode('box'); box.parmTuple('size').set((8, 6, 10))\n"
            "    box.parmTuple('t').set((x, 3, 0)); merge.setInput(i, box)\n"
            "merge.setDisplayFlag(True); merge.setRenderFlag(True)\n"
            "obj.createNode('geo', 'ground').createNode('grid').parmTuple('size').set((600, 600))\n"
            "board = obj.createNode('geo', 'billboard'); board.parmTuple('t').set((0, 10, 30))\n"
            "board.createNode('box').parmTuple('size').set((200, 20, 0.5))\n")
        data = self.rig(subject="/obj/village", view_from=0.0)
        self.assertIn("a surface", data["subject_stands_on"])
        self.assertIn("blocked", data["note"])
        houdini.value(CLEAR + hills)
        # A person on that land: the person is the subject, and whoever holds
        # the camera stands on the slope.
        houdini.value(
            "x, z = 60.0, 40.0\nimport math\n"
            f"y = {ground}\n"
            "man = hou.node('/obj').createNode('geo', 'person'); man.parmTuple('t').set((x, y + 0.9, z))\n"
            "man.createNode('box').parmTuple('size').set((0.5, 1.8, 0.3))\n"
            "dome = hou.node('/obj').createNode('geo', 'sky_dome')\n"
            "ball = dome.createNode('sphere'); ball.parm('type').set('poly'); ball.parm('freq').set(6)\n"
            "ball.parmTuple('rad').set((4000, 4000, 4000))\n")
        data = self.rig()
        self.assertEqual((data["subject"], data["shot"]), (["/obj/person"], "medium"))
        self.assertFalse(data["ground_added"])
        self.assertEqual(data["subject_stands_on"], "a surface in the scene: /obj/land")
        self.assertTrue(0.2 <= data["camera"]["height_above_ground_m"] <= 1.81)
        self.assertLess(data["camera"]["distance_to_subject_m"], 12.0)
        self.assertGreater(data["camera"]["clip_near_far_m"][1], 4000.0)    # the dome is in
        # A sphere around it all: the tool does not say what it is. The sun
        # stays, and the reply says what shades the subject and what to do.
        self.assertEqual(data["lighting"], "afternoon")
        self.assertEqual(data["light_on_subject"],
                         {"sky_seen_percent": 0, "sun_reaches": "0 of 9 points of the subject",
                          "shaded_by": ["/obj/sky_dome"]})
        self.assertIn("in the way: /obj/sky_dome", data["note"])
        self.assertIn("pass its path in ignore", data["note"])
        self.assertEqual([one["path"] for one in data["over_camera"]], ["/obj/sky_dome"])
        self.assertIn("look_sun", houdini.value(OBJ, "_rig('/obj')"))
        # Told to leave it out, every check looks through it, and it is
        # still in the picture.
        data = self.rig(ignore="/obj/sky_dome")
        self.assertEqual(data["subject"], ["/obj/person"])
        self.assertEqual(data["light_on_subject"]["sun_reaches"], "9 of 9 points of the subject")
        self.assertGreater(data["light_on_subject"]["sky_seen_percent"], 80)
        self.assertNotIn("shaded_by", data["light_on_subject"])
        self.assertNotIn("over_camera", data)
        self.assertIn("Left out of every check as asked: /obj/sky_dome", data["note"])
        self.assertGreater(data["camera"]["clip_near_far_m"][1], 4000.0)
        self.assertLess(data["camera"]["distance_to_subject_m"], 12.0)

    def test_a_room_is_reported_not_guessed_and_studio_lights_stay_inside_it(self):
        # People a metre apart all round, open sky: the camera comes in among them.
        houdini.value(
            CLEAR + "obj = hou.node('/obj')\n"
            "obj.createNode('geo', 'ground').createNode('grid').parmTuple('size').set((100, 100))\n"
            "for i in range(-4, 5):\n"
            "    for j in range(-4, 5):\n"
            "        name = 'hero' if (i, j) == (0, 0) else 'extra_%d_%d' % (i + 4, j + 4)\n"
            "        one = obj.createNode('geo', name); one.parmTuple('t').set((i, 0.9, j))\n"
            "        one.createNode('box').parmTuple('size').set((0.5, 1.8, 0.3))\n")
        data = self.rig(subject="/obj/hero")
        self.assertEqual(data["lighting"], "afternoon")
        self.assertIn("nearer than they are", data["note"])     # in among them
        self.assertLess(data["camera"]["distance_to_subject_m"], 3.0)
        self.assertGreater(data["light_on_subject"]["sky_seen_percent"], 40)
        self.assertNotIn("over_camera", data)
        # Someone in a hall, one shell with its normals outwards. Whether
        # that is a room is not for the tool to say: the sun asked for by the
        # shot stays, and the reply gives what was measured, by path.
        for size, hall in (((10, 3, 10), "(-5, 0, -5), (5, 3, 5)"), ((6, 3, 6), "(-3, 0, -3), (3, 3, 3)")):
            houdini.value(
                CLEAR + "obj = hou.node('/obj')\n"
                "room = obj.createNode('geo', 'room'); room.parm('ty').set(1.5)\n"
                f"room.createNode('box').parmTuple('size').set({size})\n"
                "man = obj.createNode('geo', 'person'); man.parm('ty').set(0.9)\n"
                "man.createNode('box').parmTuple('size').set((0.5, 1.8, 0.3))\n")
            data = self.rig(subject="/obj/person")
            self.assertEqual((data["lighting"], data["shot"], data["ground_added"]),
                             ("afternoon", "medium", False), size)
            self.assertEqual(data["light_on_subject"],
                             {"sky_seen_percent": 0, "sun_reaches": "0 of 9 points of the subject",
                              "shaded_by": ["/obj/room"]}, size)
            self.assertIn("does not decide whether the subject is indoors", data["note"])
            self.assertIn('lighting="studio"', data["note"])
            self.assertEqual(data["subject_stands_on"], "a surface in the scene: /obj/room")
            self.assertEqual([one["path"] for one in data["over_camera"]], ["/obj/room"])
            self.assertAlmostEqual(data["over_camera"][0]["m_above"], 3.0 - 1.08, delta=0.02)
            self.assertEqual(houdini.value(OBJ, "_rig('/obj')"), ["look_cam", "look_sky", "look_sun"])
            self.assertTrue(houdini.value(OBJ, f"_inside('/obj/look_cam', {hall})"), size)
            # Told it is a room: the lamps and the camera are inside it, and
            # the camera stands on the floor, not on the roof.
            data = self.rig(subject="/obj/person", lighting="studio")
            self.assertEqual((data["lighting"], data["shot"], data["ground_added"]),
                             ("studio", "medium", False))
            self.assertNotIn("indoors", data["note"])
            self.assertEqual(data["light_on_subject"], {"sky_seen_percent": 0})
            self.assertEqual(houdini.value(OBJ, "_rig('/obj')"),
                             ["look_ambient", "look_cam", "look_fill", "look_key", "look_rim"])
            for node in ("look_cam", "look_key", "look_fill", "look_rim"):
                self.assertTrue(houdini.value(OBJ, f"_inside('/obj/{node}', {hall})"), (node, size))
            height = houdini.value(OBJ, "_where(_cam())[1]")
            self.assertTrue(0.9 <= height <= 1.8, height)
            self.assertAlmostEqual(data["camera"]["height_above_ground_m"], height, delta=0.01)
            self.assertLessEqual(houdini.value(OBJ, "_in_view('/obj/person')"), 0.75)
        self.assertIn("nearer than they are", data["note"])         # the small one moved it in
        # A studio lit from the right when asked.
        self.rig(subject="/obj/person", lighting="studio", sun_side="right")
        self.assertGreater(houdini.value(OBJ, "_from_lamp('/obj/look_key', '/obj/person')"), 0.0)
        self.assertLess(houdini.value(OBJ, "_from_lamp('/obj/look_fill', '/obj/person')"), 0.0)
        # Told the room is to be looked through, it is the outdoors: the
        # room held the person up, so now nothing does.
        data = self.rig(subject="/obj/person", ignore="/obj/room")
        self.assertEqual(data["light_on_subject"],
                         {"sky_seen_percent": 100, "sun_reaches": "9 of 9 points of the subject"})
        self.assertIn("nothing under it", data["subject_stands_on"])
        self.assertIn("Left out of every check as asked: /obj/room", data["note"])
        self.assertNotIn("nearer than they are", data["note"])
        # The same on a stage. Golden hour brings its haze whatever the rays
        # found: no part of the light hangs on a measure.
        houdini.value(
            CLEAR + "stage = hou.node('/stage')\n"
            "room = stage.createNode('cube', 'room'); room.parm('primpath').set('/world/room')\n"
            "room.parm('size').set(1); room.parmTuple('s').set((10, 3, 10)); room.parm('ty').set(1.5)\n"
            "man = stage.createNode('cube', 'person'); man.setInput(0, room)\n"
            "man.parm('primpath').set('/world/person'); man.parm('size').set(1)\n"
            "man.parmTuple('s').set((0.5, 1.8, 0.3)); man.parm('ty').set(0.9)\n"
            "man.setDisplayFlag(True)\n")
        data = self.rig(subject="/world/person")
        self.assertEqual(data["lighting"], "afternoon")
        self.assertEqual(data["light_on_subject"]["shaded_by"], ["/world/room"])
        self.assertEqual(data["subject_stands_on"], "a surface in the scene: /world/room")
        self.assertIn("does not decide whether the subject is indoors", data["note"])
        data = self.rig(subject="/world/person", lighting="golden_hour")
        self.assertEqual(data["lighting"], "golden_hour")
        self.assertEqual(data["light_on_subject"]["sun_reaches"], "0 of 9 points of the subject")
        self.assertIn("look_haze", houdini.value(STAGE, "_rig('/stage')"))
        self.assertGreater(data["haze_density_per_m"], 0.0)
        data = self.rig(subject="/world/person", lighting="studio")
        self.assertEqual(data["lighting"], "studio")
        self.assertNotIn("indoors", data["note"])
        data = self.rig(subject="/world/person", ignore="/world/room")
        self.assertEqual(data["light_on_subject"],
                         {"sky_seen_percent": 100, "sun_reaches": "9 of 9 points of the subject"})
        self.assertIn("Left out of every check as asked: /world/room", data["note"])
        self.assertTrue(houdini.value(STAGE, "_stg().GetPrimAtPath('/world/room').IsValid()"))
        self.refused("No prim at /world/nothing", subject="/world/person", ignore="/world/nothing")

    def test_what_is_ignored_is_left_out_of_every_check_and_stays_in_the_picture(self):
        scene = (CLEAR + "obj = hou.node('/obj')\n"
                 "statue = obj.createNode('geo', 'statue'); statue.parm('ty').set(1)\n"
                 "statue.createNode('box').parmTuple('size').set((1, 2, 1))\n"
                 "obj.createNode('geo', 'ground').createNode('grid').parmTuple('size').set((100, 100))\n"
                 "props = obj.createNode('subnet', 'props')\n"
                 "case = props.createNode('geo', 'glass'); case.parm('ty').set(1.5)\n"
                 "case.createNode('box', 'pane').parmTuple('size').set((2, 3, 2))\n"
                 "shade = props.createNode('geo', 'parasol'); shade.parm('ty').set(40)\n"
                 "shade.createNode('grid').parmTuple('size').set((300, 300))\n")
        houdini.value(scene)
        # A glass case round a statue, under a wide parasol: both are met as
        # what they are to a ray, and named.
        data = self.rig(subject="/obj/statue")
        self.assertEqual(data["view_of_subject"],
                         {"hidden": "9 of 9 points", "in_the_way": ["/obj/props/glass"]})
        self.assertEqual(data["light_on_subject"]["sun_reaches"], "0 of 9 points of the subject")
        self.assertEqual(data["light_on_subject"]["shaded_by"], ["/obj/props/glass"])
        self.assertIn("In the camera's way: /obj/props/glass", data["note"])
        self.assertEqual([one["path"] for one in data["over_camera"]], ["/obj/props/parasol"])
        far = data["camera"]["clip_near_far_m"][1]
        # Left out by the subnet they are in, by object and by SOP: the same.
        for ignore, left in (("/obj/props", ["/obj/props/glass", "/obj/props/parasol"]),
                             ("/obj/props/glass, /obj/props/parasol",
                              ["/obj/props/glass", "/obj/props/parasol"]),
                             ("/obj/props/glass/pane", ["/obj/props/glass"])):
            data = self.rig(subject="/obj/statue", ignore=ignore)
            self.assertNotIn("view_of_subject", data, ignore)
            self.assertIn("Left out of every check as asked: " + ", ".join(left) + ".", data["note"])
            self.assertNotIn("In the camera's way", data["note"])
            self.assertEqual(data["subject_stands_on"], "a surface in the scene: /obj/ground")
            if len(left) == 2:
                self.assertEqual(data["light_on_subject"],
                                 {"sky_seen_percent": 100,
                                  "sun_reaches": "9 of 9 points of the subject"})
                self.assertNotIn("over_camera", data)
            else:
                self.assertEqual([one["path"] for one in data["over_camera"]],
                                 ["/obj/props/parasol"])
            # They are still shown, and the camera's far plane still holds them.
            self.assertTrue(houdini.value("pass", "hou.node('/obj/props/glass').isObjectDisplayed()"))
            self.assertEqual(data["camera"]["clip_near_far_m"][1], far)
        # The subject is never left out, whatever the list says; the ground
        # can be, and then nothing holds the subject up.
        data = self.rig(subject="/obj/statue", ignore="/obj/statue /obj/props /obj/ground")
        self.assertEqual(data["subject"], ["/obj/statue"])
        self.assertIn("part of the subject, so not left out: /obj/statue.", data["note"])
        self.assertIn("as asked: /obj/ground, /obj/props/glass, /obj/props/parasol.", data["note"])
        self.assertIn("nothing under it", data["subject_stands_on"])
        self.assertTrue(data["ground_added"])
        # With no subject named, what is left out is not guessed as it.
        data = self.rig(ignore="/obj/props")
        self.assertEqual(data["subject"], ["/obj/statue"])
        self.refused("No node at /obj/nothing", subject="/obj/statue", ignore="/obj/nothing")

    def test_hidden_parts_copies_of_rig_lights_and_blank_names(self):
        # A character's subnet with a hidden 60 m collision proxy: the body is framed.
        houdini.value(
            CLEAR + "obj = hou.node('/obj')\n"
            "obj.createNode('geo', 'ground').createNode('grid').parmTuple('size').set((200, 200))\n"
            "rig = obj.createNode('subnet', 'hero_rig')\n"
            "body = rig.createNode('geo', 'body'); body.parm('ty').set(0.9)\n"
            "body.createNode('box').parmTuple('size').set((0.5, 1.8, 0.3))\n"
            "proxy = rig.createNode('geo', 'collision_proxy'); proxy.parm('ty').set(5)\n"
            "proxy.createNode('box').parmTuple('size').set((60, 10, 60))\n"
            "proxy.setDisplayFlag(False)\n")
        data = self.rig(subject="/obj/hero_rig")
        self.assertEqual(data["shot"], "medium")
        for got, wanted in zip(data["subject_size_m"], (0.5, 1.8, 0.3)):
            self.assertAlmostEqual(got, wanted, delta=0.01)
        self.assertNotIn("hidden", data["note"])
        # A subject that is all hidden is still framed, and the reply says it will not render.
        houdini.value("hou.node('/obj/hero_rig/body').setDisplayFlag(False)", "1")
        self.assertIn("hidden and will not render", self.rig(subject="/obj/hero_rig")["note"])
        houdini.value("hou.node('/obj/hero_rig/body').setDisplayFlag(True)", "1")
        # A light the user copied from the rig and renamed is theirs from then on.
        self.rig(subject="/obj/hero_rig", lighting="studio")
        houdini.value("copy = hou.copyNodesTo([hou.node('/obj/look_key')], hou.node('/obj'))[0]\n"
                      "copy.setName('my_kicker')", "1")
        data = self.rig(subject="/obj/hero_rig", lighting="studio")
        self.assertEqual(houdini.value(OBJ, "_rig('/obj')"),
                         ["look_ambient", "look_cam", "look_fill", "look_key", "look_rim"])
        self.assertIsNotNone(houdini.value("pass", "hou.node('/obj/my_kicker').path()"))
        self.assertIn("/obj/my_kicker", data["note"])               # a light of the scene's own
        # A subject of spaces or commas is no subject: it is guessed.
        houdini.value("hou.node('/obj/my_kicker').destroy()", "1")
        for blank in (" ", " , "):
            data = self.rig(subject=blank)
            self.assertIn("it was guessed", data["note"])
            self.assertEqual(data["subject"], ["/obj/hero_rig/body"])

    def test_a_failed_build_in_obj_puts_back_lights_and_leaves_no_files(self):
        state = ("(_rig('/obj'), hou.node('/obj/look_key').evalParm('light_intensity'),"
                 " hou.node('/obj/look_cam').evalParm('focal'),"
                 " hou.node('/stage/to_disk').inputs()[0].name())")
        files = ("len(glob.glob(os.path.join(tempfile.gettempdir(), "
                 "'look_rig_%d_*.cpio' % os.getpid())))")
        houdini.value(
            CLEAR + "obj = hou.node('/obj')\n"
            "cup = obj.createNode('geo', 'cup'); cup.parm('ty').set(0.15)\n"
            "cup.createNode('box').parmTuple('size').set((0.2, 0.3, 0.2))\n"
            "stage = hou.node('/stage')\n"
            "ball = stage.createNode('sphere', 'ball')\n"
            "rop = stage.createNode('usdrender_rop', 'to_disk'); rop.setInput(0, ball)\n")
        self.rig(subject="/obj/cup")
        houdini.value("hou.node('/obj/look_key').parm('light_intensity').set(7.5)", "1")
        before = houdini.value(OBJ, state)
        count = houdini.value("import glob, os, tempfile", files)
        patch = ("from houdini_copilot_bridge.handlers import look_handlers\n"
                 "if not hasattr(look_handlers, '_real_set'):\n"
                 "    look_handlers._real_set = look_handlers._set\n"
                 "def _bad(node, values):\n"
                 "    if node.name() == 'look_rim':\n"
                 "        raise hou.OperationFailed('the lamp fell')\n"
                 "    look_handlers._real_set(node, values)\n")
        houdini.value(patch + "look_handlers._set = _bad", "1")
        try:
            self.refused("the lamp fell", subject="/obj/cup")
        finally:
            houdini.value(patch + "look_handlers._set = look_handlers._real_set", "1")
        self.assertEqual(houdini.value(OBJ, state), before)
        self.assertEqual(before[1], 7.5)                            # the user's own change
        self.assertEqual(houdini.value("import glob, os, tempfile", files), count)
        self.rig(subject="/obj/cup")                                # and it still replaces itself
        self.assertEqual(len(houdini.value(OBJ, "_rig('/obj')")), 6)
        self.assertEqual(houdini.value("import glob, os, tempfile", files), count)

    def test_what_no_render_shows_does_not_block_and_a_heavy_stage_is_met_as_boxes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "unseen.usda"
            path.write_text(UNSEEN)
            houdini.value(CLEAR + "layer = hou.node('/stage').createNode('sublayer', 'asset')\n"
                          f"layer.parm('filepath1').set({path.as_posix()!r})\n"
                          "layer.setDisplayFlag(True)\n")
            # A hidden wall, a guide, a class and an instancer's prototype
            # all stand before the camera, and none of them is there.
            data = self.rig(subject="/world/person", view_from=0.0)
            self.assertNotIn("blocked", data["note"])
            self.assertNotIn("hides", data["note"])
            self.assertNotIn("between the subject and the sun", data["note"])
            self.assertGreater(houdini.value(STAGE, "_usd_cam()")[2], 4.0)
            self.assertAlmostEqual(houdini.value(STAGE, "_usd_cam()")[0], 0.0, delta=0.01)

            path = Path(folder) / "street.usda"
            path.write_text(STREET)
            houdini.value(CLEAR + "layer = hou.node('/stage').createNode('sublayer', 'asset')\n"
                          f"layer.parm('filepath1').set({path.as_posix()!r})\n"
                          "layer.setDisplayFlag(True)\n")
            # From the side, the next house stands in the way.
            whole = self.rig(subject="/world/house1", view_from=90.0, shot="portrait")
            self.assertIn("was blocked", whole["note"])
            self.assertNotIn("met as their boxes", whole["note"])
            # With a budget this stage is over, instanced things are met as
            # their boxes, and the answer is the same.
            patch = "from houdini_copilot_bridge.handlers import look_handlers\n"
            houdini.value(patch + "look_handlers.POLYGONS = 300", "1")
            try:
                boxed = self.rig(subject="/world/house1", view_from=90.0, shot="portrait")
                trees = self.rig(subject="/world/trees")
            finally:
                houdini.value(patch + "look_handlers.POLYGONS = 4000000", "1")
            self.assertIn("met as their boxes", boxed["note"])
            self.assertIn("with 6 things farther off met as their boxes", boxed["note"])
            self.assertIn("was blocked", boxed["note"])
            self.assertEqual(boxed["camera"]["position"], whole["camera"]["position"])
            self.assertFalse(boxed["ground_added"])
            self.assertIn("a surface", trees["subject_stands_on"])
            self.assertAlmostEqual(trees["camera"]["looks_at"][0], 327.5, delta=1.0)
            # A plain mesh is opened whatever it weighs. One heavier than
            # the whole budget still leaves half of it for the instanced
            # things nearest the subject: not all of them are boxes.
            houdini.value(
                "field = hou.node('/obj').createNode('geo', 'field'); grid = field.createNode('grid')\n"
                "grid.parmTuple('size').set((900, 900)); grid.parm('rows').set(21); grid.parm('cols').set(21)\n"
                "grid.parm('ty').set(-0.5)\n"
                "more = hou.node('/stage').createNode('sopimport', 'field')\n"
                "more.setInput(0, hou.node('/stage/asset')); more.parm('soppath').set(grid.path())\n"
                "more.parm('primpath').set('/world/field'); more.setDisplayFlag(True)\n", "1")
            houdini.value(patch + "look_handlers.POLYGONS = 400", "1")
            try:
                heavy = self.rig(subject="/world/house1", view_from=90.0, shot="portrait")
            finally:
                houdini.value(patch + "look_handlers.POLYGONS = 4000000", "1")
            self.assertIn("with 6 things farther off met as their boxes", heavy["note"])
            self.assertIn("was blocked", heavy["note"])

    def test_a_stage_gets_a_physical_sky_and_render_settings(self):
        houdini.value(CLEAR + HERO)
        data = self.rig(subject="/world/hero", lighting="golden_hour")
        self.assertEqual((data["context"], data["shot"], data["ground_added"]),
                         ("solaris", "medium", False))
        self.assertEqual(houdini.value(STAGE, "_errors()"), [])
        self.assertEqual(houdini.value(STAGE, "_rig('/stage')"),
                         ["look_cam", "look_haze", "look_render", "look_sky"])
        self.assertEqual(houdini.value(STAGE, "hou.node('/stage').displayNode().name()"),
                         "look_render")
        # Golden hour: a low sun from the camera's side, off its axis.
        self.assertTrue(2 <= houdini.value(STAGE, "_usd_elevation()") <= 10)
        self.assertAlmostEqual(houdini.value(STAGE, "_usd_off_axis()"),
                               data["key_light"]["angle_from_camera_deg"], delta=2.0)
        self.assertTrue(30.0 <= data["key_light"]["angle_from_camera_deg"] <= 80.0)
        self.assertNotIn("sky_fill_stops_under", data["key_light"])   # the sky decides that itself
        self.assertLess(houdini.value(STAGE, "_usd_from_sun()"), -0.3)  # from the picture's left
        self.assertEqual(houdini.value(STAGE, "_attr('/cameras/look_cam', 'fStop')"),
                         data["camera"]["fstop"])
        self.assertEqual(data["camera"]["fstop"], 4.0)
        # The hero is in frame; the lens is set, focused on it.
        self.assertTrue(0.6 <= houdini.value(STAGE, "_usd_in_view('/world/hero')") <= 0.72)
        distance = houdini.value(STAGE, "_usd_distance('/world/hero')")
        self.assertAlmostEqual(houdini.value(STAGE, "_attr('/cameras/look_cam', 'focusDistance')"),
                               distance, delta=0.01 * distance)
        self.assertGreater(houdini.value(STAGE, "_attr('/cameras/look_cam', 'fStop')"), 0.0)
        # USD keeps lens lengths in tenths of a scene unit: 40 mm is 4.0 here.
        self.assertAlmostEqual(
            houdini.value(STAGE, "_attr('/cameras/look_cam', 'focalLength')")
            / houdini.value(STAGE, "_attr('/cameras/look_cam', 'horizontalAperture')"),
            40.0 / 36.0, delta=0.01)
        near, far = houdini.value(STAGE, "list(_attr('/cameras/look_cam', 'clippingRange'))")
        self.assertLessEqual(near, 0.61)
        self.assertGreater(far, 90.0)
        # Depth of field and motion blur are on where Karma reads them.
        self.assertLess(houdini.value(STAGE, "_attr('/cameras/look_cam', 'shutter:open')"), 0.0)
        self.assertGreater(houdini.value(STAGE, "_attr('/cameras/look_cam', 'shutter:close')"), 0.0)
        render = "hou.node('/stage/look_render')"
        self.assertEqual(
            houdini.value(STAGE, f"[{render}.evalParm(n) for n in ('enabledof', 'enablemblur')]"),
            [1, 1])
        self.assertEqual(houdini.value(STAGE, f"{render}.evalParm('camera')"), "/cameras/look_cam")
        self.assertIn("on, in look_render", data["depth_of_field_and_motion_blur"])
        # The haze holds the camera and the whole set, not only the hero.
        self.assertTrue(houdini.value(STAGE, "_fog_holds(['/world/hero', '/world/ground'])"))
        # Thin enough that the far end of the set and the low sun come through it.
        density = houdini.value(STAGE, "hou.node('/stage/look_haze').evalParm('density')")
        self.assertAlmostEqual(density, data["haze_density_per_m"], delta=1e-6)
        self.assertTrue(0.001 <= density <= 0.5 / 60.0, density)
        with tempfile.TemporaryDirectory() as folder:
            shot = self.capture(folder, "hero")
            self.assertIn("camera /cameras/look_cam", shot["note"])
            self.assertIn("fog and haze", shot["note"])
            self.assertIn("physical sky as a plain fill light", shot["note"])
            self.assertGreater(shot["stats"]["covered"], 0.3, shot["stats"])
            self.assertGreater(shot["stats"]["luminance_p5_p50_p95"][2], 0.2, shot["stats"])
            # Studio lights instead: the sky goes, three rectangles come.
            data = self.rig(subject="/world/hero", lighting="studio")
            self.assertEqual(houdini.value(STAGE, "_rig('/stage')"),
                             ["look_ambient", "look_cam", "look_fill", "look_key", "look_render",
                              "look_rim"])
            self.assertEqual(houdini.value(STAGE, "_errors()"), [])
            studio = self.capture(folder, "studio")
            self.assertGreater(studio["stats"]["luminance_p5_p50_p95"][2], 0.25, studio["stats"])
            self.assertLess(studio["stats"]["clipped_white"], 0.2, studio["stats"])
            # Night is dark but readable and blue; an overcast sky is not blue.
            self.rig(subject="/world/hero", lighting="night")
            self.assertEqual(houdini.value(STAGE, "_rig('/stage')"),
                             ["look_cam", "look_moon", "look_render", "look_sky"])
            night = self.capture(folder, "night")["stats"]
            self.assertTrue(0.04 <= night["luminance_p5_p50_p95"][2] <= 0.5, night)
            self.assertGreater(night["mean_rgb"][2], night["mean_rgb"][0] * 1.15, night)
            data = self.rig(subject="/world/hero", lighting="overcast")
            self.assertEqual(data["key_light"]["kind"], "overcast sky, no sun")
            self.assertEqual(houdini.value(STAGE, "_errors()"), [])
            cloud = self.capture(folder, "overcast")["stats"]
            self.assertTrue(0.2 <= cloud["luminance_p5_p50_p95"][2] <= 0.95, cloud)
            self.assertLess(cloud["mean_rgb"][2], cloud["mean_rgb"][0] * 1.35, cloud)
        # Switching to /obj takes the stage rig away.
        houdini.value("hou.node('/obj').createNode('geo', 'ball').createNode('sphere')", "1")
        self.rig(subject="/obj/ball")
        self.assertEqual(houdini.value(STAGE, "_rig('/stage')"), [])
        self.assertEqual(houdini.value(STAGE, "hou.node('/stage').displayNode().name()"), "hero")
        self.assertIn("look_cam", houdini.value(OBJ, "_rig('/obj')"))

    def test_the_scene_s_own_lights_camera_and_settings_are_kept(self):
        houdini.value(
            CLEAR + HERO +
            "sun = stage.createNode('distantlight', 'my_sun'); sun.setInput(0, hero)\n"
            "sun.parm('primpath').set('/lights/my_sun'); sun.parmTuple('r').set((-40, 30, 0))\n"
            "cam = stage.createNode('camera', 'my_cam'); cam.setInput(0, sun)\n"
            "cam.parm('primpath').set('/cameras/my_cam'); cam.parmTuple('t').set((0, 1, 9))\n"
            "mine = stage.createNode('karmarendersettings', 'mine'); mine.setInput(0, cam)\n"
            "mine.parm('camera').set('/cameras/my_cam'); mine.parm('enabledof').set(0)\n"
            "mine.setDisplayFlag(True)\n")
        settings = houdini.value(STAGE, "_settings()")
        self.assertEqual(len(settings), 1)
        data = self.rig(subject="/world/hero")
        self.assertIn("none added", data["lighting"])
        self.assertEqual(data["lights"], [])
        self.assertEqual(houdini.value(STAGE, "_rig('/stage')"), ["look_cam"])
        self.assertEqual(houdini.value(STAGE, "_lights()"), ["/lights/my_sun"])
        self.assertEqual(houdini.value(STAGE, "_settings()"), settings)
        self.assertEqual(houdini.value(STAGE, "_stg().GetMetadata('renderSettingsPrimPath')"),
                         settings[0])
        self.assertEqual(houdini.value(STAGE, "hou.node('/stage/mine').evalParm('enabledof')"), 0)
        for kept in ("/lights/my_sun", "/cameras/my_cam", settings[0], "none were added"):
            self.assertIn(kept, data["note"])
        self.assertIn("left to the scene's own render settings",
                      data["depth_of_field_and_motion_blur"])
        # Naming a lighting adds it, and says the scene is now lit twice.
        data = self.rig(subject="/world/hero", lighting="studio")
        self.assertIn("ADDED", data["note"])
        self.assertEqual(len(houdini.value(STAGE, "_lights()")), 5)
        self.assertEqual(houdini.value(STAGE, "_settings()"), settings)
        # In /obj as well.
        houdini.value(
            CLEAR + TOWER +
            "lamp = obj.createNode('hlight', 'my_sun'); lamp.parm('light_type').set('distant')\n"
            "lamp.parmTuple('r').set((-40, 30, 0))\n"
            "obj.createNode('cam', 'my_cam')\n")
        data = self.rig(subject="/obj/tower")
        self.assertEqual(houdini.value(OBJ, "_rig('/obj')"), ["look_cam"])
        self.assertIn("/obj/my_sun", data["note"])
        self.assertIn("/obj/my_cam", data["note"])
        # A light that is off, or turned down to nothing, is no lighting.
        houdini.value("hou.node('/obj/my_sun').parm('light_intensity').set(0)", "1")
        self.assertEqual(self.rig(subject="/obj/tower")["lighting"], "afternoon")
        houdini.value(
            CLEAR + HERO +
            "sun = stage.createNode('distantlight', 'my_sun'); sun.setInput(0, hero)\n"
            "sun.parm('primpath').set('/lights/my_sun')\n"
            "sun.parm('xn__inputsintensity_i0a').set(0); sun.setDisplayFlag(True)\n")
        self.assertEqual(self.rig(subject="/world/hero")["lighting"], "afternoon")

    def test_nodes_added_after_the_rig_and_nodes_that_read_the_stage_keep_working(self):
        # A node put after the rig, then the rig built again: its render
        # settings are there, and the reply does not speak of them as the user's.
        houdini.value(CLEAR + HERO)
        self.rig(subject="/world/hero")
        houdini.value("tweak = hou.node('/stage').createNode('null', 'my_tweak')\n"
                      "tweak.setInput(0, hou.node('/stage/look_render')); tweak.setDisplayFlag(True)",
                      "1")
        data = self.rig(subject="/world/hero")
        self.assertEqual(houdini.value(STAGE, "_settings()"), ["/Render/look_render"])
        self.assertEqual(houdini.value(STAGE, "_rig('/stage')"),
                         ["look_cam", "look_render", "look_sky"])
        self.assertEqual(houdini.value(STAGE, "hou.node('/stage/my_tweak').inputs()[0].name()"),
                         "hero")
        self.assertIn("on, in look_render", data["depth_of_field_and_motion_blur"])
        self.assertNotIn("has render settings", data["note"])
        self.assertEqual(len(houdini.value(STAGE, "_lights()")), 2)     # one sky and its sun
        # A render node that reads the display node reads the rig from then on.
        houdini.value(
            CLEAR + HERO +
            "mine = stage.createNode('karmarendersettings', 'mine'); mine.setInput(0, hero)\n"
            "mine.setDisplayFlag(True)\n"
            "rop = stage.createNode('usdrender_rop', 'to_disk'); rop.setInput(0, mine)\n")
        data = self.rig(subject="/world/hero")
        self.assertTrue(houdini.value(STAGE, "hou.node('/stage/to_disk').inputs()[0].name()")
                        .startswith("look_"))
        self.assertIn("/stage/to_disk", data["note"])
        self.assertIn("/cameras/look_cam", houdini.value(
            STAGE, "[str(p.GetPath()) for p in hou.node('/stage/to_disk').inputs()[0].stage().Traverse()]"))
        # Building again, or in /obj, hands the render node back what it read.
        houdini.value("hou.node('/obj').createNode('geo', 'ball').createNode('sphere')", "1")
        self.rig(subject="/obj/ball")
        self.assertEqual(houdini.value(STAGE, "hou.node('/stage/to_disk').inputs()[0].name()"),
                         "mine")

    def test_a_build_that_fails_brings_back_the_rig_that_was_there(self):
        state = "(_rig('/stage'), hou.node('/stage').displayNode().name(), _lights())"
        houdini.value(CLEAR + HERO)
        self.rig(subject="/world/hero")
        before = houdini.value(STAGE, state)
        patch = ("from houdini_copilot_bridge.handlers import look_handlers\n"
                 "if not hasattr(look_handlers, '_real_set'):\n"
                 "    look_handlers._real_set = look_handlers._set\n"
                 "def _bad(node, values):\n"
                 "    if node.type().name().startswith('karmaphysicalsky'):\n"
                 "        raise hou.OperationFailed('the sky fell')\n"
                 "    look_handlers._real_set(node, values)\n")
        houdini.value(patch + "look_handlers._set = _bad", "1")
        try:
            self.refused("the sky fell", subject="/world/hero", lighting="midday")
        finally:
            houdini.value(patch + "look_handlers._set = look_handlers._real_set", "1")
        self.assertEqual(houdini.value(STAGE, state), before)
        self.assertEqual(houdini.value(STAGE, "_errors()"), [])
        # A stage whose display node is broken says so, and /obj still works.
        houdini.value(
            CLEAR + TOWER +
            "bad = hou.node('/stage').createNode('pythonscript', 'broken')\n"
            "bad.parm('python').set('raise ValueError(\"no\")'); bad.setDisplayFlag(True)\n")
        self.refused("/stage/broken has errors", context="solaris")
        self.assertEqual(self.rig()["subject"], ["/obj/tower"])

    def test_instances_are_seen_and_an_instancer_s_prototypes_are_not_scenery(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "street.usda"
            path.write_text(STREET)
            houdini.value(CLEAR + "layer = hou.node('/stage').createNode('sublayer', 'asset')\n"
                          f"layer.parm('filepath1').set({path.as_posix()!r})\n"
                          "layer.setDisplayFlag(True)\n")
            # A house that is an instance has geometry to frame, and its lamp is a light.
            data = self.rig(subject="/world/house1")
            self.assertEqual(data["shot"], "medium")
            for got, wanted in zip(data["subject_size_m"], (10.0, 6.0, 8.0)):   # long, high, wide
                self.assertAlmostEqual(got, wanted, delta=0.01)
            self.assertAlmostEqual(data["camera"]["looks_at"][0], 30.0, delta=0.01)
            self.assertIn("none added", data["lighting"])
            self.assertIn("/world/house1/lamp", data["note"])
            self.assertFalse(data["ground_added"])
            # The trees are where their instancer puts them, not where the prototype sits.
            data = self.rig(subject="/world/trees")
            self.assertAlmostEqual(data["camera"]["looks_at"][0], 327.5, delta=1.0)
            self.assertAlmostEqual(data["camera"]["looks_at"][2], 327.5, delta=1.0)
            self.assertLess(data["subject_size_m"][0], 60.0)
            guessed = self.rig()["subject"]
            self.assertIn("/world/trees", guessed)
            self.assertFalse([name for name in guessed if "Prototypes" in name], guessed)
            # A piece of a prototype is shown or not as the group it is in
            # inside the prototype says: a hidden roof shades nobody.
            for seen in ("inherited", "invisible"):
                path = Path(folder) / f"posts_{seen}.usda"
                path.write_text(POSTS.format(seen=seen))
                houdini.value(CLEAR + "layer = hou.node('/stage').createNode('sublayer', 'asset')\n"
                              f"layer.parm('filepath1').set({path.as_posix()!r})\n"
                              "layer.setDisplayFlag(True)\n")
                data = self.rig(subject="/world/person")
                self.assertEqual(data["subject_stands_on"], "a surface in the scene: /world/floor")
                if seen == "invisible":
                    self.assertGreater(data["light_on_subject"]["sky_seen_percent"], 95, seen)
                    self.assertEqual(data["light_on_subject"]["sun_reaches"],
                                     "9 of 9 points of the subject", seen)
                    self.assertNotIn("over_camera", data)
                else:
                    self.assertLess(data["light_on_subject"]["sky_seen_percent"], 60, seen)
                    self.assertEqual([one["path"] for one in data["over_camera"]],
                                     ["/world/posts"], seen)
            # An instancer with no extent written is as big as its instances,
            # whichever way the stage is turned (USD's own box of it is not).
            before = self.rig(subject="/world/posts")
            for got, wanted in zip(before["subject_size_m"], (0.2, 3.0, 0.2)):
                self.assertAlmostEqual(got, wanted, delta=0.002)
            houdini.value("turn = hou.node('/stage').createNode('xform', 'turn')\n"
                          "turn.setInput(0, hou.node('/stage/asset'))\n"
                          "turn.parm('primpattern').set('/world')\n"
                          "turn.parmTuple('t').set((40, 0, -15)); turn.parm('ry').set(30)\n"
                          "turn.setDisplayFlag(True)\n", "1")
            after = self.rig(subject="/world/posts", view_from=55.0)
            self.assertEqual(after["subject_size_m"], before["subject_size_m"])
            self.assertEqual(after["shot"], before["shot"])
            self.assertAlmostEqual(after["camera"]["distance_to_subject_m"],
                                   before["camera"]["distance_to_subject_m"], delta=0.005)

    def test_only_its_own_nodes_are_replaced_and_a_failed_call_changes_nothing(self):
        state = "(_rig('/stage'), _rig('/obj'), hou.node('/stage').displayNode().name())"
        houdini.value(
            CLEAR + TOWER +
            "obj.createNode('geo', 'look_dev_ball').createNode('sphere')\n"
            "hou.node('/obj/look_dev_ball').parm('tx').set(60)\n" + HERO +
            "mats = stage.createNode('materiallibrary', 'look_materials'); mats.setInput(0, hero)\n"
            "mats.setDisplayFlag(True)\n")
        self.rig(subject="/world/hero")
        before = houdini.value(STAGE, state)
        self.assertEqual(before, [["look_cam", "look_materials", "look_render", "look_sky"],
                                  ["look_dev_ball"], "look_render"])
        # A call that fails leaves the rig that was there, and its camera.
        self.refused("No geometry at the prim path /world/nothing", subject="/world/nothing")
        self.refused("Unknown shot", subject="/world/hero", shot="selfie")
        self.assertEqual(houdini.value(STAGE, state), before)
        self.assertEqual(houdini.value("from houdini_copilot_bridge import headless_capture",
                                       "headless_capture.chosen_camera"), "/cameras/look_cam")
        # A rig in /obj next: the stage one goes, the user's nodes stay.
        self.rig(subject="/obj/tower")
        self.assertEqual(houdini.value(STAGE, state),
                         [["look_materials"], ["look_cam", "look_dev_ball", "look_sky", "look_sun"],
                          "look_materials"])
        self.refused("No node at /obj/nothing", subject="/obj/nothing")
        self.assertEqual(houdini.value(OBJ, "_rig('/obj')"),
                         ["look_cam", "look_dev_ball", "look_sky", "look_sun"])

    def test_a_sheet_seen_from_under_it_is_said_to_be_seen_from_behind(self):
        # Land named as the subject with ground="no": the camera stands at the
        # subject's lowest point, which on relief is under its surface, and
        # sees every polygon from its back. The reply says so. From on top
        # of it (ground="subject"), and a box seen from outside, it does not.
        houdini.value(
            CLEAR + "land = hou.node('/obj').createNode('geo', 'land')\n"
            "grid = land.createNode('grid'); grid.parmTuple('size').set((1000, 1000))\n"
            "grid.parm('rows').set(60); grid.parm('cols').set(60)\n"
            "lift = land.createNode('attribwrangle'); lift.setInput(0, grid)\n"
            "lift.parm('snippet').set('@P.y = 100 + 100 * sin(@P.x * 0.004) * cos(@P.z * 0.003);')\n"
            "lift.setDisplayFlag(True); lift.setRenderFlag(True)\n")
        data = self.rig(subject="/obj/land", ground="no", lighting="afternoon")
        met = data["view_of_subject"]["from_behind"]
        back, rest = met.split(" of ")
        self.assertEqual(back, rest.split(" ")[0])                  # every line meets a back side
        self.assertIn("sees the subject from behind", data["note"])
        data = self.rig(subject="/obj/land", ground="subject")
        self.assertNotIn("from_behind", data.get("view_of_subject", {}))
        self.assertNotIn("from behind", data["note"])
        houdini.value(
            CLEAR + "box = hou.node('/obj').createNode('geo', 'box')\n"
            "box.createNode('box').parmTuple('size').set((2, 2, 2)); box.parm('ty').set(1)\n")
        data = self.rig(subject="/obj/box")
        self.assertNotIn("from_behind", data.get("view_of_subject", {}))
        self.assertNotIn("from behind", data["note"])

    def test_the_camera_stands_on_the_hillside_not_under_it(self):
        # A tower on a slope that rises towards the camera's side: the camera
        # is 1.4 m above the ground where it stands, however steep.
        for slope in (0.2, 1.0):
            houdini.value(
                CLEAR + "hill = hou.node('/obj').createNode('geo', 'hill')\n"
                "grid = hill.createNode('grid'); grid.parmTuple('size').set((200, 200))\n"
                "grid.parm('rows').set(50); grid.parm('cols').set(50)\n"
                "lift = hill.createNode('attribwrangle'); lift.setInput(0, grid)\n"
                f"lift.parm('snippet').set('@P.y = (@P.z + 100) * {slope};')\n"
                "lift.setDisplayFlag(True); lift.setRenderFlag(True)\n"
                "tower = hou.node('/obj').createNode('geo', 'tower')\n"
                f"tower.parm('ty').set({100 * slope + 14})\n"
                "tower.createNode('box').parmTuple('size').set((8, 30, 8))\n")
            data = self.rig(subject="/obj/tower", view_from=0.0)
            self.assertEqual(data["shot"], "huge")
            self.assertEqual(houdini.value(OBJ, "_errors()"), [])
            x, y, z = houdini.value(OBJ, "list(_where(_cam()))")
            self.assertGreater(z, 5.0, slope)                           # uphill of the tower
            self.assertAlmostEqual(y, (z + 100) * slope + 1.4, delta=0.05, msg=slope)
            self.assertAlmostEqual(data["camera"]["height_above_ground_m"], 1.4, delta=0.05)
            # (Its box, with the corners that are under the slope.)
            self.assertLessEqual(houdini.value(OBJ, "_in_view('/obj/tower')"), 0.95, slope)
            self.assertFalse(data["ground_added"])
        # A stage: the tower on a tilted slab.
        houdini.value(
            CLEAR + "stage = hou.node('/stage')\n"
            "slab = stage.createNode('cube', 'slab'); slab.parm('primpath').set('/world/slab')\n"
            "slab.parm('size').set(1); slab.parmTuple('s').set((300, 0.2, 300)); slab.parm('rx').set(10)\n"
            "tower = stage.createNode('cube', 'tower'); tower.setInput(0, slab)\n"
            "tower.parm('primpath').set('/world/tower'); tower.parm('size').set(1)\n"
            "tower.parmTuple('s').set((8, 30, 8)); tower.parm('ty').set(14.5)\n"
            "tower.setDisplayFlag(True)\n")
        data = self.rig(subject="/world/tower", view_from=0.0)
        self.assertEqual((data["context"], data["shot"]), ("solaris", "huge"))
        x, y, z = houdini.value(STAGE, "_usd_cam()")
        # Turned 10 degrees about X, the slab drops towards +Z.
        slab_top = -math.tan(math.radians(10)) * z + 0.1 / math.cos(math.radians(10))
        self.assertGreater(z, 5.0)
        self.assertAlmostEqual(y, slab_top + 1.4, delta=0.05)
        self.assertEqual(houdini.value(STAGE, "_rig('/obj')"), [])      # the probe is gone

    def test_a_wall_in_the_way_moves_the_camera_and_a_room_takes_it_inside(self):
        houdini.value(
            CLEAR + "obj = hou.node('/obj')\n"
            "statue = obj.createNode('geo', 'statue'); statue.parm('ty').set(1)\n"
            "statue.createNode('box').parmTuple('size').set((1, 2, 1))\n"
            "obj.createNode('geo', 'ground').createNode('grid').parmTuple('size').set((100, 100))\n"
            "wall = obj.createNode('geo', 'wall'); wall.parmTuple('t').set((0, 4, 3))\n"
            "wall.createNode('box').parmTuple('size').set((14, 8, 0.3))\n")
        data = self.rig(subject="/obj/statue", view_from=0.0)
        self.assertIn("blocked", data["note"])
        self.assertLess(houdini.value(OBJ, "_where(_cam())[2]"), 2.8)   # not behind the wall
        self.assertLessEqual(houdini.value(OBJ, "_in_view('/obj/statue')"), 0.71)
        # A table in a closed room 3.6 by 2.6 by 4 metres: camera and lamps
        # would all stand outside it.
        houdini.value(
            CLEAR + "obj = hou.node('/obj')\n"
            "room = obj.createNode('geo', 'room'); room.parm('ty').set(1.3)\n"
            "room.createNode('box').parmTuple('size').set((3.6, 2.6, 4))\n"
            "chair = obj.createNode('geo', 'chair'); chair.parm('ty').set(0.45)\n"
            "chair.createNode('box').parmTuple('size').set((1.4, 0.9, 0.8))\n")
        data = self.rig(subject="/obj/chair")
        self.assertIn("nearer than they are", data["note"])
        self.assertEqual((data["lighting"], data["ground_added"]), ("studio", False))
        room = "(-1.8, 0, -2), (1.8, 2.6, 2)"
        for node in ("look_cam", "look_key", "look_fill", "look_rim"):
            self.assertTrue(houdini.value(OBJ, f"_inside('/obj/{node}', {room})"), node)
        self.assertGreater(max(light["distance_m"] for light in data["lights"][:3]), 0.5)
        self.assertLess(min(light["distance_m"] for light in data["lights"][:3]), 2.0)
        self.assertLessEqual(houdini.value(OBJ, "_in_view('/obj/chair')"), 0.65)
        self.assertLess(data["camera"]["focal_mm"], 90.0)
        with tempfile.TemporaryDirectory() as folder:
            stats = self.capture(folder, "room")["stats"]
        self.assertGreater(stats["luminance_p5_p50_p95"][2], 0.15, stats)   # not a black frame
        # A tower through a canopy: what hides it is named, and so is what
        # is over the camera. The sun still reaches it.
        houdini.value(
            CLEAR + TOWER +
            "roof = obj.createNode('geo', 'canopy'); roof.parm('ty').set(6)\n"
            "roof.createNode('grid').parmTuple('size').set((120, 120))\n")
        data = self.rig(subject="/obj/tower")
        self.assertIn("hides much of the subject", data["note"])
        self.assertIn("In the camera's way: /obj/canopy", data["note"])
        self.assertEqual(data["view_of_subject"],
                         {"hidden": "9 of 9 points", "in_the_way": ["/obj/canopy"]})
        self.assertEqual([one["path"] for one in data["over_camera"]], ["/obj/canopy"])
        self.assertAlmostEqual(data["over_camera"][0]["m_above"], 4.6, delta=0.01)
        self.assertEqual((data["lighting"], data["camera"]["focal_mm"]), ("afternoon", 28.0))
        self.assertAlmostEqual(data["camera"]["height_above_ground_m"], 1.4, delta=0.01)
        # A body in a jacket. Named alone, the jacket is in the way of the
        # camera and of the sun, and the reply says so by path; named with
        # what it wears, nothing is.
        houdini.value(
            CLEAR + "obj = hou.node('/obj')\n"
            "body = obj.createNode('geo', 'body'); body.parm('ty').set(0.9)\n"
            "body.createNode('box').parmTuple('size').set((0.5, 1.8, 0.3))\n"
            "coat = obj.createNode('geo', 'jacket'); coat.parm('ty').set(1.1)\n"
            "coat.createNode('box').parmTuple('size').set((0.7, 0.9, 0.5))\n"
            "obj.createNode('geo', 'ground').createNode('grid').parmTuple('size').set((40, 40))\n")
        data = self.rig(subject="/obj/body")
        self.assertEqual(data["view_of_subject"]["in_the_way"], ["/obj/jacket"])
        self.assertEqual(data["light_on_subject"]["shaded_by"], ["/obj/jacket"])
        self.assertIn("name them with it", data["note"])
        self.assertEqual(data["lighting"], "afternoon")         # and no lamps for a room
        self.assertGreater(data["camera"]["distance_to_subject_m"], 3.0)
        data = self.rig(subject="/obj/body /obj/jacket")
        self.assertNotIn("view_of_subject", data)
        self.assertNotIn("hides", data["note"])
        self.assertNotIn("In the camera's way", data["note"])
        self.assertEqual(data["light_on_subject"],
                         {"sky_seen_percent": 100, "sun_reaches": "9 of 9 points of the subject"})
        self.assertEqual(data["lighting"], "afternoon")
        self.assertEqual(data["camera"]["focal_mm"], 40.0)
        self.assertTrue(0.6 <= data["camera"]["subject_fills_frame"] <= 0.71)
        self.assertGreater(data["camera"]["distance_to_subject_m"], 3.0)
        # The same on a stage, with a wall the body leans on.
        cube = ('    def Cube "%s"\n    {\n        double size = 1\n'
                '        double3 xformOp:translate = %s\n        float3 xformOp:scale = %s\n'
                '        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]\n    }\n')
        text = ('#usda 1.0\n(\n    defaultPrim = "world"\n    metersPerUnit = 1\n    upAxis = "Y"\n)\n'
                'def Xform "world"\n{\n' + cube % ("body", (0, 0.9, 0), (0.5, 1.8, 0.3))
                + cube % ("jacket", (0, 1.1, 0), (0.7, 0.9, 0.5))
                + cube % ("ground", (0, -0.1, 0), (40, 0.2, 40))
                + cube % ("wall", (0, 1.5, 0.3), (8, 3, 0.2)) + "}\n")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "worn.usda"
            path.write_text(text)
            houdini.value(CLEAR + "layer = hou.node('/stage').createNode('sublayer', 'asset')\n"
                          f"layer.parm('filepath1').set({path.as_posix()!r})\n"
                          "layer.setDisplayFlag(True)\n")
            alone = self.rig(subject="/world/body", view_from=180.0)
            data = self.rig(subject="/world/body /world/jacket", view_from=0.0)
        self.assertEqual(alone["view_of_subject"]["in_the_way"], ["/world/jacket"])
        self.assertNotIn("hides", data["note"])
        self.assertIn("was blocked", data["note"])              # by the wall, from the front
        self.assertNotIn("view_of_subject", data)
        self.assertEqual(data["lighting"], "afternoon")
        self.assertEqual(data["subject_stands_on"], "a surface in the scene: /world/ground")

    def test_houses_on_a_wide_terrain_keep_the_ground_in_the_picture(self):
        houdini.value(
            CLEAR + "obj = hou.node('/obj')\n"
            "obj.createNode('geo', 'terrain').createNode('grid').parmTuple('size').set((3000, 3000))\n"
            "village = obj.createNode('subnet', 'village')\n"
            "for i in range(12):\n"
            "    house = village.createNode('geo', 'house%d' % i)\n"
            "    house.parmTuple('t').set(((i % 4) * 14 - 21, 3, (i // 4) * 16 - 16))\n"
            "    house.createNode('box').parmTuple('size').set((8, 6, 10))\n")
        data = self.rig(subject="/obj/village")
        self.assertEqual(data["subject"], ["/obj/village"])
        self.assertGreater(data["subject_size_m"][0], 40.0)
        self.assertEqual(houdini.value(OBJ, "_errors()"), [])
        self.assertLessEqual(houdini.value(OBJ, "_cam().evalParm('near')"), 0.8 + 1e-6)
        self.assertGreater(houdini.value(OBJ, "_cam().evalParm('far')"), 2100.0)
        self.assertFalse(data["ground_added"])
        with tempfile.TemporaryDirectory() as folder:
            stats = self.capture(folder, "village")["stats"]
        self.assertGreater(stats["covered"], 0.4, stats)        # ground from the feet to the horizon

    def test_a_moving_subject_is_held_over_its_whole_path(self):
        houdini.value(
            CLEAR + TOWER +
            "car = obj.createNode('geo', 'car'); car.parm('ty').set(0.7)\n"
            "car.createNode('box').parmTuple('size').set((1.8, 1.4, 4.4))\n"
            "car.parm('tx').setExpression('20 + ($F - 1) * 0.5')\n"
            "hou.playbar.setFrameRange(1, 240); hou.playbar.setPlaybackRange(1, 240)\n"
            "hou.setFrame(1)\n")
        # Nothing said: it is framed where it is, and the reply says it may move.
        data = self.rig(subject="/obj/car", shot="action")
        self.assertIn("changes with time", data["note"])
        self.assertIn("hold_path=True", data["note"])
        self.assertNotIn("subject_path_size_m", data)
        self.assertNotIn("moves over", data["note"])
        data = self.rig(subject="/obj/car", shot="action", hold_path=True)
        self.assertIn("moves over frames 1 to 240", data["note"])
        self.assertNotIn("changes with time", data["note"])
        self.assertAlmostEqual(data["subject_size_m"][0], 4.4, delta=0.01)   # the car itself
        self.assertGreater(data["subject_path_size_m"][0], 100.0)           # and its path
        self.assertEqual(self.rig(subject="/obj/car", hold_path=True)["shot"],
                         "medium")                                           # by the car's size
        self.rig(subject="/obj/car", shot="action", hold_path=True)
        for frame in (1, 120, 240):
            self.assertLessEqual(
                houdini.value(OBJ + f"hou.setFrame({frame})\n", "_in_view('/obj/car')"), 0.8, frame)
        houdini.value("hou.setFrame(1)", "1")
        still = self.rig(subject="/obj/tower", hold_path=True)
        self.assertNotIn("moves over", still["note"])
        self.assertNotIn("changes with time", still["note"])
        # Measuring stops when it takes too long, and says so: one look is
        # always taken, at the far end of the range.
        patch = "from houdini_copilot_bridge.handlers import look_handlers\n"
        houdini.value(patch + "look_handlers.BUDGET = -1.0", "1")
        try:
            slow = self.rig(subject="/obj/car", shot="action", hold_path=True)
        finally:
            houdini.value(patch + "look_handlers.BUDGET = 5.0", "1")
        # (Which end is the far one hangs on the frame this request's thread
        # of the test server is at: half the path at least.)
        self.assertRegex(slow["note"], r"besides the current frame it was looked at on frame "
                                       r"(1|240) of 1 to 240")
        self.assertGreater(slow["subject_path_size_m"][0], 55.0)
        # A stage animated by its nodes is measured by cooking it at other frames.
        houdini.value(CLEAR + HERO + "hero.parm('tx').setExpression('($F - 1) * 0.25')\n"
                      "hou.playbar.setFrameRange(1, 240); hou.playbar.setPlaybackRange(1, 240)\n"
                      "hou.setFrame(1)\n")
        self.assertIn("changes with time", self.rig(subject="/world/hero")["note"])
        data = self.rig(subject="/world/hero", hold_path=True)
        self.assertIn("moves over frames 1 to 240", data["note"])
        self.assertGreater(data["subject_path_size_m"][0], 55.0)
        # (The frame is set in the call that measures: each request thread of
        # the test server keeps its own idea of the current frame.)
        for frame in (1, 240):
            self.assertLessEqual(houdini.value(STAGE + f"hou.setFrame({frame})\n",
                                               "_usd_in_view('/world/hero')"), 0.75, frame)
        houdini.value("hou.setFrame(1)", "1")
        # The playbar is left alone: other frames are cooked without going to them.
        source = ROOT / "houdini/scripts/python/houdini_copilot_bridge/handlers/look_handlers.py"
        self.assertNotIn("setFrame", source.read_text(encoding="utf-8"))

    def test_a_stage_in_centimetres_is_measured_in_metres_and_z_up_is_refused(self):
        def scene(folder: str, unit: float, up: str) -> None:
            per = 1.0 / unit
            flat = (f"({40 * per:g}, {0.2 * per:g}, {40 * per:g})", f"(0, {-0.1 * per:g}, 0)",
                    f"({0.5 * per:g}, {1.8 * per:g}, {0.3 * per:g})", f"(0, {0.9 * per:g}, 0)")
            if up == "Z":
                flat = (f"({40 * per:g}, {40 * per:g}, {0.2 * per:g})", f"(0, 0, {-0.1 * per:g})",
                        f"({0.5 * per:g}, {0.3 * per:g}, {1.8 * per:g})", f"(0, 0, {0.9 * per:g})")
            path = Path(folder) / f"scene_{up}.usda"
            path.write_text(USDA.format(unit=unit, up=up, floor_size=flat[0], floor_at=flat[1],
                                        person_size=flat[2], person_at=flat[3]))
            houdini.value(CLEAR + "layer = hou.node('/stage').createNode('sublayer', 'asset')\n"
                          f"layer.parm('filepath1').set({path.as_posix()!r})\n"
                          "layer.setDisplayFlag(True)\n")

        with tempfile.TemporaryDirectory() as folder:
            scene(folder, 0.01, "Y")
            data = self.rig(subject="/world/person", lighting="studio")
            self.assertEqual(data["shot"], "medium")
            for got, wanted in zip(data["subject_size_m"], (0.5, 1.8, 0.3)):
                self.assertAlmostEqual(got, wanted, delta=0.01)
            self.assertIn("0.01 m", data["scene_units"])
            self.assertEqual(houdini.value(STAGE, "_errors()"), [])
            # The camera is at 0.6 of the person's height, in the stage's centimetres.
            self.assertAlmostEqual(houdini.value(STAGE, "_usd_cam()")[1], 108.0, delta=1.0)
            self.assertTrue(0.6 <= houdini.value(STAGE, "_usd_in_view('/world/person')") <= 0.72)
            distance = houdini.value(STAGE, "_usd_distance('/world/person')")
            self.assertAlmostEqual(
                houdini.value(STAGE, "_attr('/cameras/look_cam', 'focusDistance')"),
                distance, delta=0.01 * distance)
            self.assertAlmostEqual(data["camera"]["focus_distance_m"], distance / 100.0, delta=0.02)
            self.assertAlmostEqual(data["camera"]["height_above_ground_m"], 1.08, delta=0.02)
            self.assertFalse(data["ground_added"])
            # The lights are metres away, not centimetres, and light it as they do in metres.
            key = houdini.value(STAGE, "list(_xf('/lights/look_key').ExtractTranslation())")
            self.assertGreater(max(abs(v) for v in key), 100.0)
            stats = self.capture(folder, "cm")["stats"]
            self.assertGreater(stats["luminance_p5_p50_p95"][2], 0.25, stats)
            self.assertLess(stats["clipped_white"], 0.2, stats)
            # Haze is per metre of air: a hundred times thinner per centimetre.
            data = self.rig(subject="/world/person", lighting="golden_hour")
            self.assertAlmostEqual(
                houdini.value(STAGE, "hou.node('/stage/look_haze').evalParm('density')")
                / (data["haze_density_per_m"] * 0.01), 1.0, delta=1e-3)
            self.assertGreater(data["haze_density_per_m"], 0.001)
            # Turned and moved, the stage in centimetres gives the same shot.
            before = self.rig(subject="/world/person", lighting="studio")
            houdini.value("turn = hou.node('/stage').createNode('xform', 'turn')\n"
                          "turn.setInput(0, hou.node('/stage/asset'))\n"
                          "turn.parm('primpattern').set('/world')\n"
                          "turn.parmTuple('t').set((2500, 0, -900)); turn.parm('ry').set(33)\n"
                          "turn.setDisplayFlag(True)\n", "1")
            after = self.rig(subject="/world/person", lighting="studio", view_from=58.0)
            self.assertEqual(after["subject_size_m"], before["subject_size_m"])
            for key in ("distance_to_subject_m", "focus_distance_m", "height_above_ground_m",
                        "subject_fills_frame"):
                self.assertAlmostEqual(after["camera"][key], before["camera"][key], delta=0.011,
                                       msg=key)
            c, s = math.cos(math.radians(33)), math.sin(math.radians(33))
            places = [(after["camera"]["position"], before["camera"]["position"]),
                      (after["camera"]["looks_at"], before["camera"]["looks_at"])]
            places += [(mine["position"], theirs["position"])
                       for mine, theirs in zip(after["lights"], before["lights"])
                       if "position" in theirs]
            self.assertEqual(len(places), 5)
            for mine, theirs in places:                 # in the stage's centimetres
                x, y, z = mine[0] - 2500, mine[1], mine[2] + 900
                self.assertLess(math.dist((x * c - z * s, y, z * c + x * s), theirs), 1.5,
                                (mine, theirs))
            scene(folder, 1.0, "Z")
            self.refused("Z-up", subject="/world/person")
            self.assertEqual(houdini.value(STAGE, "_rig('/stage')"), [])

    def test_instancers_inside_instancers_are_opened_where_they_stand_and_in_bounded_time(self):
        import random
        import time
        random.seed(4)
        slats = ", ".join(f"({x * 0.5 - 9.75:g}, 0, 0)" for x in range(40))
        trees = ", ".join(f"({200 + (i % 10) * 8}, 0, {200 + (i // 10) * 8})" for i in range(100))
        leaves = ", ".join(f"({random.uniform(-3, 3):.2f}, {random.uniform(4, 9):.2f}, "
                           f"{random.uniform(-3, 3):.2f})" for _ in range(2000))
        text = f"""#usda 1.0
(
    defaultPrim = "world"
    metersPerUnit = 1
    upAxis = "Y"
)
def Xform "world"
{{
    def Cube "ground"
    {{
        double size = 1
        double3 xformOp:translate = (0, -0.1, 0)
        float3 xformOp:scale = (900, 0.2, 900)
        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]
    }}
    def Cube "person"
    {{
        double size = 1
        double3 xformOp:translate = (0, 0.9, 0)
        float3 xformOp:scale = (0.5, 1.8, 0.3)
        uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]
    }}
    def PointInstancer "fences"
    {{
        float xformOp:rotateY = 90
        uniform token[] xformOpOrder = ["xformOp:rotateY"]
        point3f[] positions = [(3, 0, 0), (-3, 0, 0)]
        quath[] orientations = [(0.7071, 0, 0.7071, 0), (0.7071, 0, 0.7071, 0)]
        int[] protoIndices = [0, 0]
        rel prototypes = </world/fences/Prototypes/fence>
        def Scope "Prototypes"
        {{
            def Xform "fence"
            {{
                def PointInstancer "slats"
                {{
                    point3f[] positions = [{slats}]
                    int[] protoIndices = [{", ".join("0" for _ in range(40))}]
                    rel prototypes = </world/fences/Prototypes/fence/slats/Prototypes/slat>
                    def Scope "Prototypes"
                    {{
                        def Cube "slat"
                        {{
                            double size = 1
                            double3 xformOp:translate = (0, 2, 0)
                            float3 xformOp:scale = (0.5, 4, 0.1)
                            uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:scale"]
                        }}
                    }}
                }}
            }}
        }}
    }}
    def PointInstancer "forest"
    {{
        point3f[] positions = [{trees}]
        int[] protoIndices = [{", ".join("0" for _ in range(100))}]
        rel prototypes = </world/forest/Prototypes/tree>
        def Scope "Prototypes"
        {{
            def Xform "tree"
            {{
                def PointInstancer "leaves"
                {{
                    point3f[] positions = [{leaves}]
                    int[] protoIndices = [{", ".join("0" for _ in range(2000))}]
                    rel prototypes = </world/forest/Prototypes/tree/leaves/Prototypes/leaf>
                    def Scope "Prototypes"
                    {{
                        def Mesh "leaf"
                        {{
                            point3f[] points = [(-0.05, 0, 0), (0.05, 0, 0), (0.05, 0.1, 0), (-0.05, 0.1, 0), (0.05, 0.2, 0), (-0.05, 0.2, 0)]
                            int[] faceVertexCounts = [4, 4]
                            int[] faceVertexIndices = [0, 1, 2, 3, 3, 2, 4, 5]
                            float3[] extent = [(-0.05, 0, 0), (0.05, 0.2, 0)]
                        }}
                    }}
                }}
            }}
        }}
    }}
}}
"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "nested.usda"
            path.write_text(text)
            houdini.value(CLEAR + "layer = hou.node('/stage').createNode('sublayer', 'asset')\n"
                          f"layer.parm('filepath1').set({path.as_posix()!r})\n"
                          "layer.setDisplayFlag(True)\n")
            # Two fences of instanced slats, each turned by its instance and
            # again by the instancer: they end up at z = 3 and z = -3, 20 m
            # long, and hide the person from the front, the back and both
            # diagonals. 200,000 instanced leaves are opened in seconds.
            started = time.monotonic()
            whole = self.rig(subject="/world/person", view_from=0.0)
            self.assertLess(time.monotonic() - started, 25.0)
            self.assertIn("the camera stands at 90 instead", whole["note"])
            self.assertNotIn("met as", whole["note"])
            self.assertIn("a surface", whole["subject_stands_on"])
            # The forest is where its instancer and its leaves put it.
            forest = self.rig(subject="/world/forest")
            for got, wanted in zip(forest["subject_size_m"], (78.0, 5.2, 78.0)):
                self.assertAlmostEqual(got, wanted, delta=0.6)
            # Over the budget, the nearest things are still opened or met as
            # their boxes, nearest first, and the answer is the same.
            patch = "from houdini_copilot_bridge.handlers import look_handlers\n"
            houdini.value(patch + "look_handlers.POLYGONS = 1000", "1")
            try:
                boxed = self.rig(subject="/world/person", view_from=0.0)
                houdini.value(patch + "look_handlers.BOXES = 1", "1")
                fewer = self.rig(subject="/world/person", view_from=0.0)
            finally:
                houdini.value(patch + "look_handlers.POLYGONS = 4000000\n"
                              "look_handlers.BOXES = 200000", "1")
            self.assertIn("102 things farther off met as their boxes", boxed["note"])
            self.assertEqual(boxed["camera"]["position"], whole["camera"]["position"])
            # One box only: the nearest thing gets it, the far ones are left out.
            self.assertIn("1 thing farther off met as its box and 101 beyond those left out",
                          fewer["note"])
            self.assertIn("a surface", fewer["subject_stands_on"])

    def test_what_shades_the_subject_is_named_and_the_sun_moves_to_reach_it_or_stays(self):
        dome = ("dome = obj.createNode('geo', 'backdrop')\n"
                "ball = dome.createNode('sphere'); ball.parm('type').set('mesh')\n"
                "ball.parm('rows').set(13); ball.parm('cols').set(24)\n"
                "ball.parmTuple('rad').set(({r}, {r}, {r}))\n")
        person = ("obj = hou.node('/obj')\n"
                  "man = obj.createNode('geo', 'person'); man.parm('ty').set(0.9)\n"
                  "man.createNode('box').parmTuple('size').set((0.5, 1.8, 0.3))\n")
        ground = "obj.createNode('geo', 'ground').createNode('grid').parmTuple('size').set((200, 200))\n"
        lit = {"sky_seen_percent": 100, "sun_reaches": "9 of 9 points of the subject"}
        dark = {"sky_seen_percent": 0, "sun_reaches": "0 of 9 points of the subject",
                "shaded_by": ["/obj/backdrop"]}

        def box(name, size, at):
            return (f"b = obj.createNode('geo', {name!r}); b.parmTuple('t').set({at})\n"
                    f"b.createNode('box').parmTuple('size').set({size})\n")

        # A sphere round a person on a ground, 45 m or 2.5 m across: it
        # shuts out the sun and the sky, and the reply says so. What it is
        # (a sky, a wall) the tool does not say: the sun asked for stays.
        for radius in (45, 2.5):
            houdini.value(CLEAR + person + ground + dome.format(r=radius))
            data = self.rig(subject="/obj/person")
            self.assertEqual((data["lighting"], data["shot"]), ("afternoon", "medium"), radius)
            self.assertEqual(data["light_on_subject"], dark, radius)
            self.assertEqual(data["key_light"]["altitude_deg"], 28.0)
            self.assertEqual(data["subject_stands_on"], "a surface in the scene: /obj/ground")
            self.assertIn("does not decide whether the subject is indoors", data["note"])
            self.assertIn("look_sun", houdini.value(OBJ, "_rig('/obj')"))
            self.assertEqual("nearer than they are" in data["note"], radius == 2.5)
            # Told to look through it, both give the very same shot.
            data = self.rig(subject="/obj/person", ignore="/obj/backdrop")
            self.assertEqual(data["light_on_subject"], lit, radius)
            self.assertEqual(data["key_light"]["altitude_deg"], 28.0)
            self.assertAlmostEqual(data["camera"]["distance_to_subject_m"], 5.334, delta=0.01)
            self.assertNotIn("indoors", data["note"])
        # With no ground in it, the dome's bottom far below is what is under
        # the person: the reply says so, and it is the caller who says the
        # dome is a backdrop.
        houdini.value(CLEAR + person + dome.format(r=500))
        data = self.rig(subject="/obj/person")
        self.assertEqual(data["subject_stands_on"], "nothing: it hangs 500 m above /obj/backdrop")
        self.assertFalse(data["ground_added"])
        self.assertIn("pass that in ignore", data["note"])
        data = self.rig(subject="/obj/person", ignore="/obj/backdrop")
        self.assertIn("nothing under it", data["subject_stands_on"])
        self.assertTrue(data["ground_added"])
        self.assertIn('ground="no" if it flies', data["note"])

        # A courtyard with 6 m walls: the afternoon sun does not get over
        # them, a higher one does, and the reply names the wall.
        yard = (box("north", (12.4, 6, 0.2), (0, 3, -6.1)) + box("south", (12.4, 6, 0.2), (0, 3, 6.1))
                + box("east", (0.2, 6, 12.4), (6.1, 3, 0)) + box("west", (0.2, 6, 12.4), (-6.1, 3, 0)))
        houdini.value(CLEAR + person + ground + yard)
        data = self.rig(subject="/obj/person")
        self.assertEqual(data["lighting"], "afternoon")
        self.assertEqual(data["key_light"]["altitude_deg"], 50.0)
        self.assertIn("(/obj/south) shades the subject from a sun 28 degrees up", data["note"])
        self.assertEqual(data["light_on_subject"]["sun_reaches"], "9 of 9 points of the subject")
        self.assertNotIn("shaded_by", data["light_on_subject"])
        self.assertTrue(20 < data["light_on_subject"]["sky_seen_percent"] < 60)
        self.assertNotIn("indoors", data["note"])
        self.assertAlmostEqual(houdini.value(OBJ, "_elevation('/obj/look_sun')"), 50.0, delta=0.5)
        # A sun whose side was asked for is not moved to the other side.
        data = self.rig(subject="/obj/person", sun_side="right")
        self.assertEqual((data["key_light"]["side_of_picture"], data["key_light"]["altitude_deg"]),
                         ("right", 50.0))
        # An alley between two 9 m walls: no sun gets in, some sky does. The
        # sun stays where it was asked, and the numbers are given.
        houdini.value(CLEAR + person + ground + box("wall_a", (0.3, 9, 60), (-1.4, 4.5, 0))
                      + box("wall_b", (0.3, 9, 60), (1.4, 4.5, 0)))
        data = self.rig(subject="/obj/person")
        self.assertEqual((data["lighting"], data["key_light"]["altitude_deg"]), ("afternoon", 28.0))
        self.assertEqual(data["light_on_subject"]["sun_reaches"], "0 of 9 points of the subject")
        self.assertTrue(3 <= data["light_on_subject"]["sky_seen_percent"] <= 20)
        self.assertTrue(set(data["light_on_subject"]["shaded_by"]) <= {"/obj/wall_a", "/obj/wall_b"})
        self.assertIn("does not decide whether the subject is indoors", data["note"])
        self.assertIn("% of the sky is open to it", data["note"])
        self.assertIn("look_sun", houdini.value(OBJ, "_rig('/obj')"))
        self.assertNotIn("look_key", houdini.value(OBJ, "_rig('/obj')"))
        # Half a sphere with its rim on the ground, and feet a centimetre
        # into that ground: shut out as by the whole one, and looked through
        # when told.
        houdini.value(CLEAR + person + "man.parm('ty').set(0.89)\n" + ground
                      + "dome = obj.createNode('geo', 'backdrop')\n"
                      "ball = dome.createNode('sphere'); ball.parm('type').set('poly')\n"
                      "ball.parm('freq').set(6); ball.parmTuple('rad').set((1000, 1000, 1000))\n"
                      "cut = dome.createNode('clip'); cut.setInput(0, ball)\n"
                      "cut.parmTuple('dir').set((0, 1, 0))\n"
                      "cut.setDisplayFlag(True); cut.setRenderFlag(True)\n")
        low, high = houdini.value(OBJ, "[_box('/obj/backdrop')[0][1], _box('/obj/backdrop')[1][1]]")
        self.assertGreater(low, -0.005)
        self.assertGreater(high, 900.0)
        data = self.rig(subject="/obj/person")
        self.assertEqual(data["light_on_subject"], dark)
        data = self.rig(subject="/obj/person", ignore="/obj/backdrop")
        self.assertEqual(data["light_on_subject"], lit)
        self.assertEqual((data["lighting"], data["key_light"]["altitude_deg"]), ("afternoon", 28.0))
        self.assertEqual(data["subject_stands_on"], "a surface in the scene: /obj/ground")
        # Under a tree in the open, the low sun comes in under the crown.
        houdini.value(CLEAR + person + ground + box("trunk", (0.4, 4, 0.4), (1, 2, -0.5))
                      + "crown = obj.createNode('geo', 'crown'); crown.parmTuple('t').set((1, 5.5, -0.5))\n"
                      "leaf = crown.createNode('sphere'); leaf.parm('type').set('poly')\n"
                      "leaf.parmTuple('rad').set((3, 3, 3))\n")
        data = self.rig(subject="/obj/person")
        self.assertEqual((data["lighting"], data["key_light"]["altitude_deg"]), ("afternoon", 28.0))
        self.assertNotIn("shades", data["note"])
        self.assertEqual(data["light_on_subject"]["sun_reaches"], "9 of 9 points of the subject")
        self.assertTrue(50 < data["light_on_subject"]["sky_seen_percent"] < 95)
        # On a rock under a wide deck, only a low sun gets in.
        houdini.value(CLEAR + "obj = hou.node('/obj')\n" + ground
                      + box("person", (0.5, 1.8, 0.3), (0, 4.9, 0)) + box("rock", (3, 4, 3), (0, 2, 0))
                      + box("deck", (14, 1, 80), (0, 7.5, 0)))
        data = self.rig(subject="/obj/person")
        self.assertEqual((data["lighting"], data["key_light"]["altitude_deg"]), ("afternoon", 12.0))
        self.assertIn("(/obj/deck) shades the subject", data["note"])
        self.assertEqual(data["subject_stands_on"], "a surface in the scene: /obj/rock")
        self.assertEqual([one["path"] for one in data["over_camera"]], ["/obj/deck"])
        height = houdini.value(OBJ, "_where(_cam())[1]")
        self.assertLess(height, 2.0)                         # on the ground, not on the deck

        # A party in a room: fourteen people round the subject. The room and
        # a guest are named as what shades it; the camera is among them.
        ring = "".join(box(f"guest{i}", (0.5, 1.75, 0.3),
                           (round(2.0 * math.sin(i * 0.449), 3), 0.875, round(2.0 * math.cos(i * 0.449), 3)))
                       for i in range(14))
        houdini.value(CLEAR + person + box("room", (8, 2.7, 8), (0, 1.35, 0)) + ring)
        data = self.rig(subject="/obj/person")
        self.assertEqual((data["lighting"], data["ground_added"]), ("afternoon", False))
        self.assertEqual(data["light_on_subject"]["shaded_by"][0], "/obj/room")
        self.assertIn("nearer than they are", data["note"])
        self.assertTrue(houdini.value(OBJ, "_inside('/obj/look_cam', (-4, 0, -4), (4, 2.7, 4))"))
        data = self.rig(subject="/obj/person", lighting="studio")
        self.assertEqual((data["lighting"], data["ground_added"]), ("studio", False))
        for node in ("look_cam", "look_key", "look_fill", "look_rim"):
            self.assertTrue(houdini.value(OBJ, f"_inside('/obj/{node}', (-4, 0, -4), (4, 2.7, 4))"), node)

    def test_the_camera_stands_on_the_floor_and_on_the_land_whatever_is_over_them(self):
        # A statue on a plinth, above the middle of the hall's height: the
        # camera is held by someone on the floor, not standing on the roof.
        houdini.value(
            CLEAR + "obj = hou.node('/obj')\n"
            "hall = obj.createNode('geo', 'hall'); hall.parm('ty').set(2.75)\n"
            "hall.createNode('box').parmTuple('size').set((12, 5.5, 12))\n"
            "plinth = obj.createNode('geo', 'plinth'); plinth.parm('ty').set(1.5)\n"
            "plinth.createNode('box').parmTuple('size').set((1.2, 3, 1.2))\n"
            "statue = obj.createNode('geo', 'statue'); statue.parm('ty').set(4)\n"
            "statue.createNode('box').parmTuple('size').set((0.8, 2, 0.8))\n")
        data = self.rig(subject="/obj/statue")
        height = houdini.value(OBJ, "_where(_cam())[1]")
        self.assertTrue(0.9 <= height <= 2.2, height)
        self.assertTrue(houdini.value(OBJ, "_inside('/obj/look_cam', (-6, 0, -6), (6, 5.5, 6))"))
        self.assertAlmostEqual(data["camera"]["height_above_ground_m"], height, delta=0.01)
        self.assertEqual(data["subject_stands_on"], "a surface in the scene: /obj/plinth")
        self.assertEqual([one["path"] for one in data["over_camera"]], ["/obj/hall"])
        self.assertEqual(data["light_on_subject"]["shaded_by"], ["/obj/hall"])

        # Land with a canopy and a cloud over all of it: the camera stands
        # on the land, and the reply says what is over it.
        ground = "100 + 100 * math.sin(x * 0.004) * math.cos(z * 0.003)"
        houdini.value(
            CLEAR + "obj = hou.node('/obj')\n"
            "land = obj.createNode('geo', 'land')\n"
            "grid = land.createNode('grid'); grid.parmTuple('size').set((1000, 1000))\n"
            "grid.parm('rows').set(120); grid.parm('cols').set(120)\n"
            "lift = land.createNode('attribwrangle'); lift.setInput(0, grid)\n"
            "lift.parm('snippet').set('@P.y = 100 + 100 * sin(@P.x * 0.004) * cos(@P.z * 0.003);')\n"
            "lift.setDisplayFlag(True); lift.setRenderFlag(True)\n"
            "roof = obj.createNode('geo', 'canopy'); roof.parm('ty').set(230)\n"
            "roof.createNode('grid').parmTuple('size').set((1000, 1000))\n"
            "cloud = obj.createNode('geo', 'cloud'); cloud.parm('ty').set(600)\n"
            "cloud.createNode('box').parmTuple('size').set((700, 20, 700))\n")
        data = self.rig(subject="/obj/land", ground="subject")
        self.assertIn("itself", data["subject_stands_on"])
        x, y, z = houdini.value(OBJ, "list(_where(_cam()))")
        self.assertAlmostEqual(y, eval(ground) + 1.6, delta=1.0)
        self.assertIn("looks across the land", data["note"])
        self.assertNotIn("the subject is centred", data["note"])
        self.assertEqual([one["path"] for one in data["over_camera"]], ["/obj/canopy", "/obj/cloud"])
        self.assertAlmostEqual(data["over_camera"][0]["m_above"], 230.0 - y, delta=0.05)
        self.assertIn("Over the camera: /obj/canopy", data["note"])

        # A lake over the low half of the land. Named land is stood on: the
        # tool does not know the plane 100 m over the camera is water, so it
        # says the plane is there. Named, the water is stood on.
        houdini.value("hou.node('/obj/canopy').destroy(); hou.node('/obj/cloud').destroy()\n"
                      "lake = hou.node('/obj').createNode('geo', 'lake'); lake.parm('ty').set(100)\n"
                      "lake.createNode('grid').parmTuple('size').set((1000, 1000))\n", "1")
        data = self.rig(subject="/obj/land", view_from=-90.0, ground="subject")
        x, y, z = houdini.value(OBJ, "list(_where(_cam()))")
        self.assertLess(eval(ground), 50.0)                  # the bed is far down here
        self.assertAlmostEqual(y, eval(ground) + 1.6, delta=1.0)
        self.assertEqual([one["path"] for one in data["over_camera"]], ["/obj/lake"])
        self.assertAlmostEqual(data["over_camera"][0]["m_above"], 100.0 - y, delta=0.05)
        self.assertIn("name that one as the subject", data["note"])
        data = self.rig(subject="/obj/lake", view_from=-90.0, ground="subject")
        self.assertIn("itself", data["subject_stands_on"])
        self.assertAlmostEqual(houdini.value(OBJ, "_where(_cam())[1]"), 101.6, delta=0.01)
        self.assertNotIn("over_camera", data)
        data = self.rig(subject="/obj/land", view_from=90.0, ground="subject")
        x, y, z = houdini.value(OBJ, "list(_where(_cam()))")
        self.assertGreater(eval(ground), 110.0)
        self.assertAlmostEqual(y, eval(ground) + 1.6, delta=1.0)
        self.assertNotIn("over_camera", data)
        self.assertNotIn("Over the camera", data["note"])

        # A house on a lot hardly bigger than it stands on the lot, and no
        # second ground is laid on it.
        houdini.value(CLEAR + "obj = hou.node('/obj')\n"
                      "house = obj.createNode('geo', 'house'); house.parm('ty').set(3)\n"
                      "house.createNode('box').parmTuple('size').set((10, 6, 12))\n"
                      "obj.createNode('geo', 'lot').createNode('grid').parmTuple('size').set((12, 14))\n")
        data = self.rig(subject="/obj/house")
        self.assertEqual(data["subject_stands_on"], "a surface in the scene: /obj/lot")
        self.assertFalse(data["ground_added"])

        # A ground added under a coin, and under a mug whose inside bottom
        # is a little over its base, meets the base exactly: neither floats.
        for name, build in (
                ("coin", "one.createNode('box').parmTuple('size').set((0.03, 0.002, 0.03))\n"
                         "one.parm('ty').set(0.001)\n"),
                ("mug", "wall = one.createNode('box'); wall.parmTuple('size').set((0.08, 0.1, 0.08))\n"
                        "wall.parm('ty').set(0.05)\n"
                        "bottom = one.createNode('grid'); bottom.parmTuple('size').set((0.07, 0.07))\n"
                        "bottom.parm('ty').set(0.005)\n"
                        "both = one.createNode('merge'); both.setInput(0, wall); both.setInput(1, bottom)\n"
                        "both.setDisplayFlag(True); both.setRenderFlag(True)\n")):
            houdini.value(CLEAR + f"one = hou.node('/obj').createNode('geo', {name!r})\n" + build)
            data = self.rig(subject=f"/obj/{name}")
            self.assertTrue(data["ground_added"], name)
            self.assertAlmostEqual(houdini.value(OBJ, "_box('/obj/look_ground')[1][1]"), 0.0,
                                   delta=1e-7, msg=name)

        # A flat-roofed house and a town in one mesh are subjects, seen from
        # outside: nobody is put on a roof to look across it.
        houdini.value(CLEAR + "house = hou.node('/obj').createNode('geo', 'house'); house.parm('ty').set(1.5)\n"
                      "house.createNode('box').parmTuple('size').set((20, 3, 20))\n")
        data = self.rig(subject="/obj/house")
        self.assertNotIn("itself", data["subject_stands_on"])
        self.assertTrue(data["ground_added"])
        x, y, z = houdini.value(OBJ, "list(_where(_cam()))")
        self.assertGreater(math.hypot(x, z), 14.0)
        self.assertAlmostEqual(y, 1.6, delta=0.01)
        self.assertLessEqual(houdini.value(OBJ, "_in_view('/obj/house')"), 0.86)
        town = ("geo = hou.pwd().geometry()\n"
                "box = hou.sopNodeTypeCategory().nodeVerb('box')\n"
                "grid = hou.sopNodeTypeCategory().nodeVerb('grid')\n"
                "g = hou.Geometry(); grid.setParms({'size': (200, 200), 'rows': 2, 'cols': 2})\n"
                "grid.execute(g, []); geo.merge(g)\n"
                "for i in range(4):\n"
                "    for j in range(4):\n"
                "        h = 30 + 7 * ((i * 3 + j * 5) % 5)\n"
                "        g = hou.Geometry()\n"
                "        box.setParms({'size': (34, h, 34), 't': (-75 + i * 50, h / 2.0, -75 + j * 50)})\n"
                "        box.execute(g, []); geo.merge(g)\n")
        houdini.value(CLEAR + "city = hou.node('/obj').createNode('geo', 'city')\n"
                      f"city.createNode('python').parm('python').set({town!r})\n")
        data = self.rig(subject="/obj/city")
        self.assertNotIn("itself", data["subject_stands_on"])
        self.assertEqual(data["camera"]["frames"], "the whole subject")
        x, y, z = houdini.value(OBJ, "list(_where(_cam()))")
        self.assertGreater(math.hypot(x, z), 150.0)
        self.assertLess(y, 3.0)
        # The ground added round the town lies a hair under its own streets.
        self.assertTrue(data["ground_added"])
        self.assertLess(houdini.value(OBJ, "_box('/obj/look_ground')[1][1]"), -1e-3)

        # The shot is picked from what shows: a post two metres long with
        # most of it in the ground is a small thing.
        houdini.value(CLEAR + "obj = hou.node('/obj')\n"
                      "post = obj.createNode('geo', 'post'); post.parm('ty').set(-0.2)\n"
                      "post.createNode('box').parmTuple('size').set((0.5, 2, 0.5))\n"
                      "obj.createNode('geo', 'ground').createNode('grid').parmTuple('size').set((50, 50))\n")
        self.assertEqual(self.rig(subject="/obj/post")["shot"], "product")
        # Many named things: the reply lists the first eight and counts them all.
        houdini.value(CLEAR + "obj = hou.node('/obj')\n"
                      "for i in range(12):\n"
                      "    one = obj.createNode('geo', 'hut%02d' % i); one.parmTuple('t').set((i * 6, 1.5, 0))\n"
                      "    one.createNode('box').parmTuple('size').set((4, 3, 4))\n")
        data = self.rig(subject=" ".join(f"/obj/hut{i:02d}" for i in range(12)))
        self.assertEqual((len(data["subject"]), data["subject_count"]), (8, 12))

    def test_measuring_over_time_keeps_to_its_time_and_is_done_only_when_asked(self):
        setup = ("import time, numpy\n"
                 "from houdini_copilot_bridge.handlers import look_handlers\n"
                 "hou.playbar.setFrameRange(1, 240); hou.playbar.setPlaybackRange(1, 240)\n"
                 "hou.setFrame({frame})\n"
                 "asked = []\n"
                 "def outer(frame):\n"
                 "    return {{'xz': numpy.array([[frame, 0.0], [frame + 1.0, 0.0], [frame + 1.0, 1.0],\n"
                 "                              [frame, 1.0]]), 'low': 0.0, 'high': 1.0}}\n"
                 "def outer_at(frame):\n"
                 "    asked.append(frame)\n"
                 "    time.sleep({cost})\n"
                 "    return outer(frame)\n"
                 "default = (look_handlers.BUDGET, look_handlers.FRAMES)\n"
                 "look_handlers.BUDGET = 1.0\n"
                 "started = time.monotonic()\n"
                 "try:\n"
                 "    whole, here, moving, said = look_handlers._over_time(outer(hou.frame()), outer_at)\n"
                 "finally:\n"
                 "    look_handlers.BUDGET = 5.0\n"
                 "took = time.monotonic() - started\n")
        # Five seconds and thirteen frames, unless a test says otherwise.
        self.assertEqual(houdini.value(CLEAR + setup.format(frame=1, cost="0.0"), "default"),
                         [5.0, 13])
        result = "(asked, moving, said, took)"
        # A slow subject: the far end of the range first, then the middle,
        # then as many frames between as the time pays for.
        asked, moving, said, took = houdini.value(CLEAR + setup.format(frame=1, cost="0.2"), result)
        self.assertEqual(asked[0], 240)
        self.assertTrue(100 <= asked[1] <= 141, asked)
        self.assertTrue(3 <= len(asked) <= 6, asked)
        self.assertLess(took, 1.8)
        self.assertEqual(moving, [1, 240, len(asked) + 1])
        self.assertIn("slow (about 0.2 s a frame)", said)
        self.assertIn(f"it was looked at on {len(asked)} frames between", said)
        # A quick one is measured on every frame, and nothing is said.
        asked, moving, said, took = houdini.value(CLEAR + setup.format(frame=1, cost="0.0"), result)
        self.assertEqual((len(asked), said), (12, ""))
        self.assertEqual(moving, [1, 240, 13])
        # From the last frame, the first is the far end.
        asked, moving, said, took = houdini.value(CLEAR + setup.format(frame=240, cost="0.0"), result)
        self.assertEqual((asked[0], len(asked)), (1, 12))
        # What a frame will cost is not foretold. One that turns out dear
        # is the last: the clock is read between looks, and a frame is not
        # begun when one as dear as the dearest so far would run over.
        asked, moving, said, took = houdini.value(
            CLEAR + setup.format(frame=1, cost="(0.7 if len(asked) == 3 else 0.01)"), result)
        self.assertEqual(len(asked), 3)
        self.assertLess(took, 1.2)
        self.assertIn("slow (about 0.7 s a frame)", said)
        # A dear one is not forgotten when cheap ones follow it: no frame is
        # begun that would run over if it cost what the dearest did.
        asked, moving, said, took = houdini.value(
            CLEAR + setup.format(frame=1, cost="(0.4 if len(asked) == 1 else 0.05)"), result)
        self.assertTrue(4 <= len(asked) <= 9, asked)
        self.assertLess(took, 1.3)
        self.assertIn("slow (about 0.4 s a frame)", said)
        # One look is always taken, however dear: it is the far end.
        asked, moving, said, took = houdini.value(CLEAR + setup.format(frame=1, cost="1.3"), result)
        self.assertEqual(asked, [240])
        self.assertIn("besides the current frame it was looked at on frame 240", said)
        self.assertEqual(moving, [1, 240, 2])

        # Nothing is cooked at another frame unless the caller says the
        # subject moves: this tool does not tell a simulation, which cannot
        # afford that, from keyframes, which can. Each SOP here writes down
        # the frames it is cooked at.
        houdini.value(
            CLEAR + "obj = hou.node('/obj')\n"
            "hou.playbar.setFrameRange(1, 48); hou.playbar.setPlaybackRange(1, 48)\n"
            "hou.setFrame(1)\n"
            "hou.session.cooked = []\n"
            "spy = 'hou.session.cooked.append((hou.pwd().path(), hou.frame()))'\n"
            "sim = obj.createNode('geo', 'sim'); box = sim.createNode('box'); box.parm('ty').set(0.5)\n"
            "solver = sim.createNode('solver'); solver.setInput(0, box)\n"
            "seen = sim.createNode('python', 'seen'); seen.setInput(0, solver)\n"
            "seen.parm('python').set(spy)\n"
            "seen.setDisplayFlag(True); seen.setRenderFlag(True)\n"
            "car = obj.createNode('geo', 'car'); car.parm('tz').set(6)\n"
            "body = car.createNode('box')\n"
            "body.parm('ty').set(0.5); body.parm('tx').setExpression('$F * 0.1')\n"
            "seen = car.createNode('python', 'seen'); seen.setInput(0, body)\n"
            "seen.parm('python').set(spy)\n"
            "seen.setDisplayFlag(True); seen.setRenderFlag(True)\n"
            # Moved by a channel that reads the simulation: no network to walk.
            "led = obj.createNode('geo', 'led'); led.parm('tz').set(-6)\n"
            "led.createNode('box').parm('ty').set(0.5)\n"
            "led.parm('tx').setExpression('point(\"/obj/sim/seen\", 0, \"P\", 1)')\n"
            "obj.createNode('geo', 'ground').createNode('grid').parmTuple('size').set((100, 100))\n")

        def cooked(name: str) -> set:
            """The frames the object's last SOP has been cooked at."""
            return {frame for path, frame in houdini.value("pass", "hou.session.cooked")
                    if path == f"/obj/{name}/seen"}

        def stood(data: dict) -> set:
            """The one frame the reply says it looked at (the test server
            keeps a current frame for each thread that answers)."""
            self.assertNotIn("subject_path_size_m", data)
            self.assertNotIn("moves over", data["note"])
            self.assertIn("call again with hold_path=True", data["note"])
            found = re.search(r"framed where it is at frame ([\d.]+): no other frame was "
                              r"looked at", data["note"])
            self.assertTrue(found, data["note"])
            return {float(found.group(1))}

        for subject in ("/obj/sim", "/obj/car", "/obj/led", "/obj/sim /obj/car /obj/led"):
            houdini.value("hou.session.cooked = []", "1")
            at = stood(self.rig(subject=subject))
            self.assertLessEqual(cooked("sim"), at, subject)
            self.assertLessEqual(cooked("car"), at, subject)
        # Said to move, it is looked at over the range, whatever it is made
        # by: the caller knows what a frame of it costs.
        houdini.value("hou.session.cooked = []", "1")
        data = self.rig(subject="/obj/car", hold_path=True)
        self.assertIn("moves over frames 1 to 48", data["note"])
        self.assertNotIn("changes with time", data["note"])
        self.assertEqual(len(cooked("car")), 13)
        self.assertLessEqual(len(cooked("sim")), 1)
        self.rig(subject="/obj/sim", hold_path=True)
        self.assertGreater(len(cooked("sim")), 1)
        # A subject that does not change is looked at once, asked or not.
        houdini.value("hou.session.cooked = []", "1")
        data = self.rig(subject="/obj/ground", hold_path=True)
        self.assertNotIn("changes with time", data["note"])
        self.assertEqual(houdini.value("pass", "hou.session.cooked"), [])
        # On a stage the same: a solver brought in from SOPs is left at its
        # frame, and keyframes on a LOP are followed when asked.
        houdini.value("stage = hou.node('/stage')\n"
                      "move = stage.createNode('xform', 'move'); move.setInput(0, stage.createNode('cube'))\n"
                      "move.parm('tx').setExpression('$F * 0.2')\n"
                      "bring = stage.createNode('sopimport', 'bring')\n"
                      "bring.parm('soppath').set(hou.node('/obj/sim').displayNode().path())\n"
                      "bring.setDisplayFlag(True)\n"
                      "hou.session.cooked = []\n", "1")
        at = stood(self.rig(context="solaris"))
        self.assertLessEqual(cooked("sim"), at)
        houdini.value("hou.node('/stage/move').setDisplayFlag(True)", "1")
        stood(self.rig(context="solaris"))
        data = self.rig(context="solaris", hold_path=True)
        self.assertIn("moves over frames 1 to 48", data["note"])
        self.assertIn("subject_path_size_m", data)
        # No list of what a simulation is called is kept to be wrong.
        source = ROOT / "houdini/scripts/python/houdini_copilot_bridge/handlers/look_handlers.py"
        self.assertNotIn("vellum", source.read_text(encoding="utf-8").lower().replace(
            "cached simulation", ""))

    def test_wrong_arguments_and_an_empty_scene_are_clear_errors(self):
        houdini.value(CLEAR)
        self.refused("Nothing is displayed")
        houdini.value("hou.node('/obj').createNode('geo', 'box').createNode('box')", "1")
        for text, args in (("Unknown shot", {"shot": "selfie"}),
                           ("Unknown lighting", {"lighting": "disco"}),
                           ("sun_side is auto, left or right", {"sun_side": "banana"}),
                           ("view_from is a number", {"view_from": "north"}),
                           ("view_from is a number", {"view_from": "nan"}),
                           ("view_from is a number", {"view_from": "-inf"}),
                           ("hold_path is true or false", {"hold_path": "maybe"}),
                           ("ground is auto, yes, no or subject", {"ground": "terrain"}),
                           ("No node at /obj/nothing", {"subject": "/obj/nothing"}),
                           ("give what to ignore as object or subnet paths",
                            {"ignore": "/obj/nowhere"})):
            self.refused(text, **args)
        self.assertEqual(houdini.value(OBJ, "_rig('/obj')"), [])
        # Said as text, hold_path is still yes or no.
        self.assertNotIn("subject_path_size_m", self.rig(hold_path="true"))
        self.assertNotIn("subject_path_size_m", self.rig(hold_path="False"))
        # On a stage the whole stage cannot be left out, and the prims must be there.
        houdini.value(CLEAR + "cube = hou.node('/stage').createNode('cube', 'thing')\n"
                      "cube.parm('primpath').set('/world/thing'); cube.setDisplayFlag(True)\n")
        self.refused("not the whole stage", ignore="/")
        self.refused("No prim at /world/nothing", ignore="/world/nothing")
        self.refused("No prim at world/thing", ignore="world/thing")
        self.assertEqual(houdini.value(OBJ, "_rig('/stage')"), [])
        houdini.value(CLEAR + "hou.node('/obj').createNode('geo', 'box').createNode('box')\n")
        # A hidden subject is framed, and said to be hidden.
        houdini.value("hou.node('/obj/box').setDisplayFlag(False)\n"
                      "hou.node('/obj').createNode('geo', 'other').createNode('sphere')", "1")
        data = self.rig(subject="/obj/box")
        self.assertIn("hidden", data["note"])


class Corpus(unittest.TestCase):
    """The scenes of look_corpus: each as written, then moved and turned."""

    def outcome(self, data: dict) -> dict:
        """What a reply says was measured, without the numbers of the shot."""
        light = data.get("light_on_subject") or {}
        key = data.get("key_light") or {}
        return {
            "shot": data["shot"], "lighting": data["lighting"],
            "stands": data["subject_stands_on"], "ground_added": data["ground_added"],
            "sun": light.get("sun_reaches"), "shaded_by": light.get("shaded_by"),
            "sky": light.get("sky_seen_percent"),
            "in_the_way": (data.get("view_of_subject") or {}).get("in_the_way"),
            "over": [one["path"] for one in data.get("over_camera", [])],
            "altitude": key.get("altitude_deg"), "side": key.get("side_of_picture"),
            "nearer": "nearer than they are" in data["note"],
            "indoors": "does not decide whether the subject is indoors" in data["note"],
            "size": data["subject_size_m"], "moving": "subject_path_size_m" in data,
            "animated": "changes with time" in data["note"],
            "lamps_cut": "tight for the studio lamps" in data["note"],
            "land_asked": 'ground="subject"' in data["note"],
            "view": re.findall(r"the camera stands at ([-\d.]+) instead", data["note"]),
        }

    def shoot(self, scene: str, args: dict, move=(0.0, 0.0, 0.0), turn: float = 0.0):
        houdini.value(CLEAR + look_corpus.HELPERS + scene
                      + look_corpus.PLACE.format(move=move, turn=turn))
        args = dict(args, view_from=args.get("view_from", 25.0) + turn)
        started = time.monotonic()
        # In one request with the frame: the test server keeps a current
        # frame for each thread that answers.
        data = houdini.value(
            "hou.setFrame(1)\nfrom houdini_copilot_bridge.handlers import look_handlers\n"
            f"args = {args!r}\n", "look_handlers._setup_look_rig(**args)")
        return data, time.monotonic() - started

    def test_every_scene_says_what_was_measured_in_its_time(self):
        for name, scene, args, wanted in look_corpus.CASES:
            with self.subTest(name):
                data, took = self.shoot(scene, args)
                got = self.outcome(data)
                for key, value in wanted.items():
                    if key == "sky":
                        self.assertAlmostEqual(got[key], value, delta=1, msg=(name, key))
                    else:
                        self.assertEqual(got[key], value, (name, key))
                self.assertLess(took, look_corpus.CEILING, name)

    def same(self, base: dict, data: dict, move, turn: float) -> None:
        """The reply to a scene moved and turned is the reply to the scene."""
        def round_about(a: float, b: float) -> float:
            return abs((a - b + 180.0) % 360.0 - 180.0)

        def back(point) -> tuple:                       # the move and the turn about +Y, undone
            c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
            x, y, z = (point[axis] - move[axis] for axis in range(3))
            return (x * c - z * s, y, z * c + x * s)

        first, got = self.outcome(base), self.outcome(data)
        for key in ("shot", "lighting", "stands", "ground_added", "over", "nearer",
                    "side", "altitude", "indoors", "sun", "moving", "animated", "land_asked",
                    "lamps_cut"):
            self.assertEqual(got[key], first[key], key)
        for key in ("shaded_by", "in_the_way"):
            self.assertEqual(set(got[key] or ()), set(first[key] or ()), key)
        if first["sky"] is not None:
            self.assertAlmostEqual(got["sky"], first["sky"], delta=1)
        # As long, as high and as wide, whichever way it faces.
        for mine, theirs in zip(got["size"], first["size"]):
            self.assertAlmostEqual(mine, theirs, delta=0.002, msg="size")
        # A side the camera was moved round to turns with the scene.
        self.assertEqual(len(got["view"]), len(first["view"]), "view")
        for mine, theirs in zip(got["view"], first["view"]):
            self.assertLess(round_about(float(mine) - turn, float(theirs)), 0.11, "view")
        # The same shot: the same lens from the same place looking at the
        # same place, once they are moved and turned back.
        here, there = data["camera"], base["camera"]
        self.assertEqual(here["focal_mm"], there["focal_mm"])
        self.assertEqual(here["fstop"], there["fstop"])
        near = 0.002 * max(1.0, there["distance_to_subject_m"])
        for key in ("distance_to_subject_m", "focus_distance_m", "height_above_ground_m",
                    "subject_fills_frame"):
            self.assertEqual(here[key] is None, there[key] is None, key)
            if there[key] is not None:
                self.assertAlmostEqual(here[key], there[key], msg=key,
                                       delta=0.011 if key == "subject_fills_frame" else near)
        for key in ("position", "looks_at"):
            self.assertLess(math.dist(back(here[key]), there[key]), near,
                            (key, back(here[key]), there[key]))
        # The same light: the sun at the same bearing from the subject, each
        # lamp at the same place by it.
        mine, theirs = (one.get("key_light", {}).get("solar_azimuth") for one in (data, base))
        self.assertEqual(mine is None, theirs is None, "sun")
        if theirs is not None:
            self.assertLess(round_about(mine + turn, theirs), 0.11, (mine, theirs, turn))
        self.assertEqual([one.get("kind") for one in data["lights"]],
                         [one.get("kind") for one in base["lights"]])
        for mine, theirs in zip(data["lights"], base["lights"]):
            self.assertAlmostEqual(mine.get("distance_m", 0.0), theirs.get("distance_m", 0.0),
                                   delta=near)
            self.assertAlmostEqual(mine.get("size_m", 0.0), theirs.get("size_m", 0.0), delta=near)
            self.assertEqual("position" in mine, "position" in theirs)
            if "position" in theirs:
                self.assertLess(math.dist(back(mine["position"]), theirs["position"]), near,
                                (theirs["kind"], back(mine["position"]), theirs["position"]))

    def test_a_scene_moved_or_turned_says_the_same(self):
        for name, scene, args, _ in look_corpus.CASES:
            base, _ = self.shoot(scene, args)
            for move, turn in look_corpus.PLACES:
                with self.subTest(name=name, move=move, turn=turn):
                    data, took = self.shoot(scene, args, move, turn)
                    self.same(base, data, move, turn)
                    self.assertLess(took, look_corpus.CEILING)

    def test_a_stage_moved_or_turned_says_the_same(self):
        scene = ("stage = hou.node('/stage')\n"
                 "room = stage.createNode('cube', 'room'); room.parm('primpath').set('/world/room')\n"
                 "room.parm('size').set(1); room.parmTuple('s').set((3.6, 2.6, 4)); room.parm('ty').set(1.3)\n"
                 "chair = stage.createNode('cube', 'chair'); chair.setInput(0, room)\n"
                 "chair.parm('primpath').set('/world/chair'); chair.parm('size').set(1)\n"
                 "chair.parmTuple('s').set((1.4, 0.9, 0.8)); chair.parm('ty').set(0.45)\n"
                 "far = stage.createNode('cube', 'far'); far.setInput(0, chair)\n"
                 "far.parm('primpath').set('/world/far'); far.parm('size').set(1)\n"
                 "far.parmTuple('t').set((0, 0.5, -300))\n"
                 "place = stage.createNode('xform', 'place'); place.setInput(0, far)\n"
                 "place.parm('primpattern').set('/world')\n"
                 "place.parmTuple('t').set({move}); place.parm('ry').set({turn})\n"
                 "place.setDisplayFlag(True)\n")

        def shoot(args: dict, move=(0.0, 0.0, 0.0), turn: float = 0.0) -> dict:
            houdini.value(CLEAR + scene.format(move=move, turn=turn))
            reply = houdini.execute("workflow.setup_look_rig", dict(args, view_from=25.0 + turn),
                                    timeout=120)
            self.assertEqual(reply.get("status"), "success", str(reply)[:900])
            return reply["data"]

        for args in ({"subject": "/world/chair"},
                     {"subject": "/world/chair", "lighting": "afternoon"},
                     {"subject": "/world/chair", "lighting": "studio"},
                     {"subject": "/world/chair", "ignore": "/world/room"},
                     {"subject": "/world/chair", "ignore": "/world/room /world/far"},
                     {"subject": "/world/chair", "ignore": "/world"}):
            base = shoot(args)
            # The scene is what the cases above say of the same in /obj.
            self.assertEqual(base["shot"], "product")
            self.assertEqual(base["subject"], ["/world/chair"])
            self.assertEqual("nearer than they are" in base["note"], "ignore" not in args)
            # What is left out of the checks still renders: the far plane
            # holds it, 300 m off.
            self.assertGreater(base["camera"]["clip_near_far_m"][1], 300.0)
            # A subject under what is ignored is not left out of its own shot.
            self.assertEqual("part of the subject, so not left out: /world." in base["note"],
                             args.get("ignore") == "/world")
            if args.get("lighting") == "studio":
                self.assertEqual([len(one.get("position", ())) for one in base["lights"]],
                                 [3, 3, 3, 0])
            for move, turn in look_corpus.PLACES:
                with self.subTest(args=args, move=move, turn=turn):
                    self.same(base, shoot(args, move, turn), move, turn)


EVAL_RUN = ROOT / "out" / "evals" / "20261207-230126-sonnet"

# The sun's direction of travel against a camera's forward, round the up axis,
# measured on the scene and not read back from the tool.
SUN_AXIS = """
def _axis_angle(sun, cam):
    a, b = _dir(sun), _dir(cam)
    return math.degrees(math.acos(max(-1.0, min(1.0, (a[0] * b[0] + a[2] * b[2]) / (math.hypot(a[0], a[2]) * math.hypot(b[0], b[2]))))))
"""

CAMERA_STAGE = ("cam = stage.createNode('camera', 'cam'); cam.setInput(0, hero)\n"
                "cam.parm('primpath').set('/cameras/cam'); cam.parmTuple('t').set((0, 1.6, 8))\n")


def sky_stage(azimuth: float, altitude: float = 6.0) -> str:
    return (CLEAR + HERO + CAMERA_STAGE +
            "sky = stage.createNode('karmaphysicalsky', 'sky'); sky.setInput(0, cam)\n"
            f"sky.parm('primpath').set('/lights/sky'); sky.parm('solar_altitude').set({altitude})\n"
            f"sky.parm('solar_azimuth').set({azimuth}); sky.setDisplayFlag(True)\n")


class CheckShot(unittest.TestCase):
    def shot(self, **args) -> dict:
        reply = houdini.execute("workflow.check_shot", args, timeout=150)
        self.assertEqual(reply.get("status"), "success", str(reply)[:900])
        return reply["data"]

    def rig(self, **args) -> dict:
        reply = houdini.execute("workflow.setup_look_rig", args, timeout=150)
        self.assertEqual(reply.get("status"), "success", str(reply)[:900])
        return reply["data"]

    def camera(self, data: dict, path: str) -> dict:
        return next(one for one in data["cameras"] if one["path"] == path)

    def test_a_physical_sky_is_measured_through_the_sun_it_makes(self):
        # Solar Azimuth is a compass bearing: 200 puts the sun 20 degrees off the axis of
        # a camera looking down -Z, 20 puts it 160 off, and the tool says so.
        for azimuth, angle, side in ((200.0, 20.0, "left"), (20.0, 160.0, "right"),
                                     (90.0, 90.0, "right"), (180.0, 0.0, "centre")):
            with self.subTest(azimuth=azimuth):
                houdini.value(sky_stage(azimuth))
                data = self.shot(subject="/world/hero")
                self.assertEqual(data["context"], "solaris")
                cam = self.camera(data, "/cameras/cam")
                (one,) = cam["lights"]
                self.assertEqual(one["light"], "/lights/sky/sun")
                self.assertAlmostEqual(one["angle_from_camera_deg"], angle, delta=1.0)
                self.assertAlmostEqual(
                    one["angle_from_camera_deg"],
                    houdini.value(STAGE + SUN_AXIS, "_axis_angle('/lights/sky/sun', '/cameras/cam')"),
                    delta=0.1)
                self.assertEqual(one["side_of_picture"], side)
                self.assertAlmostEqual(one["elevation_deg"], 6.0, delta=0.5)
                # The sky dome is a light too, with its own parameters and no angle.
                kinds = {light["path"]: light for light in data["lights"]}
                self.assertEqual(kinds["/lights/sky/sun"]["kind"], "distant")
                self.assertEqual(kinds["/lights/sky/sky"]["kind"], "sky dome")
                self.assertEqual(kinds["/lights/sky/sky"]["sky_parameters"]["solar_azimuth"], azimuth)
                self.assertIn("direction", kinds["/lights/sky/sky"])
        self.assertIn("Solar Azimuth", " ".join(data["notes"]))

    def test_the_lens_and_where_the_camera_stands(self):
        houdini.value(sky_stage(200.0))
        data = self.shot(subject="/world/hero")
        cam = self.camera(data, "/cameras/cam")
        lens, stands = cam["lens"], cam["stands"]
        # The camera node's defaults: 50 mm on a 20.955 mm aperture, no f-stop.
        self.assertAlmostEqual(lens["focal_mm"], 50.0, places=2)
        self.assertAlmostEqual(lens["aperture_mm"], 20.955, places=2)
        self.assertAlmostEqual(lens["full_frame_focal_mm"], 85.9, delta=0.2)
        self.assertEqual(lens["fstop"], 0.0)
        self.assertIn("no depth of field", " ".join(data["notes"]))
        self.assertAlmostEqual(stands["height_above_ground_m"], 1.6, delta=0.01)
        self.assertEqual(stands["ground"], "/world/ground")
        self.assertAlmostEqual(stands["distance_to_subject_m"],
                               math.dist((0, 1.6, 8), (0, 1.0, 0)), delta=0.01)
        # An 86 mm equivalent lens 8 m from a 2 m sphere cuts it at the frame's top and bottom.
        self.assertTrue(stands["cut_by_frame"])
        self.assertGreater(stands["subject_fills_frame"], 1.0)
        self.assertAlmostEqual(stands["focus_minus_distance_m"], 5.0 - stands["distance_to_subject_m"],
                               delta=0.01)
        # Changed after the first reading: the tool reads the scene as it is now.
        houdini.value("c = hou.node('/stage/cam'); c.parm('focalLength').set(24); "
                      "c.parm('fStop').set(4); c.parm('focusDistance').set(8); c.parm('ty').set(1.2)")
        again = self.camera(self.shot(subject="/world/hero"), "/cameras/cam")
        self.assertAlmostEqual(again["lens"]["focal_mm"], 24.0, places=2)
        self.assertEqual(again["lens"]["fstop"], 4.0)
        self.assertAlmostEqual(again["stands"]["height_above_ground_m"], 1.2, delta=0.01)
        self.assertFalse(again["stands"]["cut_by_frame"])
        self.assertLess(again["stands"]["subject_fills_frame"], 1.0)
        self.assertAlmostEqual(again["stands"]["focus_minus_distance_m"],
                               8.0 - again["stands"]["distance_to_subject_m"], delta=0.01)
        near, far = again["stands"]["sharp_from_to_m"]
        self.assertLess(near, 8.0)
        self.assertTrue(far == "infinity" or far > 8.0)

    def test_an_obj_scene_with_a_camera_and_lights(self):
        houdini.value(
            CLEAR + TOWER +
            "cam = obj.createNode('cam', 'cam'); cam.parmTuple('t').set((0, 1.6, 60))\n"
            "sun = obj.createNode('hlight', 'sun'); sun.parm('light_type').set('distant')\n"
            "sun.parmTuple('r').set((-30, 40, 0)); sun.parm('light_intensity').set(2)\n"
            "sun.parm('light_exposure').set(1)\n"
            "lamp = obj.createNode('hlight', 'lamp'); lamp.parm('light_type').set('grid')\n"
            "lamp.parmTuple('t').set((6, 3, 30)); lamp.parm('light_intensity').set(1)\n"
            "off = obj.createNode('hlight', 'off'); off.parm('light_enable').set(0)\n")
        data = self.shot(subject="/obj/tower")
        self.assertEqual(data["context"], "obj")
        self.assertEqual(data["subject"]["paths"], ["/obj/tower"])
        self.assertFalse(data["subject"]["guessed"])
        self.assertEqual(data["lights_off"], ["/obj/off"])
        cam = self.camera(data, "/obj/cam")
        # Neither a render node nor a window names a camera: the only one is the capture's.
        self.assertTrue(cam["captures_through"])
        self.assertAlmostEqual(cam["lens"]["focal_mm"], 50.0, places=2)
        self.assertAlmostEqual(cam["lens"]["full_frame_focal_mm"], 50.0 / 41.4214 * 36.0, delta=0.1)
        self.assertEqual(cam["lens"]["fstop"], 5.6)
        self.assertAlmostEqual(cam["stands"]["distance_to_subject_m"],
                               math.dist((0, 1.6, 60), (0, 15, 0)), delta=0.05)
        lights = {one["light"]: one for one in cam["lights"]}
        # The sun travels along -Z turned 40 degrees: 40 off the axis, 30 up, from the right.
        self.assertAlmostEqual(lights["/obj/sun"]["angle_from_camera_deg"], 40.0, delta=0.5)
        self.assertEqual(lights["/obj/sun"]["side_of_picture"], "right")
        self.assertAlmostEqual(lights["/obj/sun"]["elevation_deg"], 30.0, delta=0.5)
        # The lamp is where it stands, seen from the subject's middle.
        self.assertAlmostEqual(lights["/obj/lamp"]["angle_from_camera_deg"],
                               math.degrees(math.atan2(6.0, 30.0)), delta=0.5)
        self.assertEqual(lights["/obj/lamp"]["side_of_picture"], "right")
        self.assertNotIn("/obj/off", lights)
        stops = {one["path"]: one["stops"] for one in data["lights"]}
        self.assertAlmostEqual(stops["/obj/sun"], 2.0, delta=0.01)       # log2(2) + 1
        self.assertAlmostEqual(stops["/obj/lamp"], 0.0, delta=0.01)
        # With none named the subject is a guess, and the reply says so.
        guessed = self.shot()
        self.assertTrue(guessed["subject"]["guessed"])
        self.assertIn("No subject was named", " ".join(guessed["notes"]))
        # With nothing to measure from, a lamp has no angle and a sun still has one.
        houdini.value("[n.destroy() for n in hou.node('/obj').children() if n.type().name() == 'geo']")
        bare = self.shot()
        self.assertNotIn("subject", bare)
        self.assertEqual([one["light"] for one in self.camera(bare, "/obj/cam")["lights"]],
                         ["/obj/sun"])

    def test_nothing_changes_in_the_scene_and_an_empty_scene_is_a_clear_error(self):
        houdini.value(sky_stage(200.0))
        before = houdini.value("sorted(n.path() for n in hou.node('/').allSubChildren())")
        self.shot(subject="/world/hero")
        self.assertEqual(houdini.value("sorted(n.path() for n in hou.node('/').allSubChildren())"),
                         before)
        houdini.value(CLEAR)
        reply = houdini.execute("workflow.check_shot", {})
        self.assertNotEqual(reply.get("status"), "success")
        self.assertIn("no camera and no light", str(reply))

    def test_the_rig_lights_for_the_scene_s_own_camera_and_adds_none(self):
        for sun_side in ("left", "right"):
            with self.subTest(sun_side=sun_side):
                houdini.value(CLEAR + HERO + CAMERA_STAGE + "cam.setDisplayFlag(True)\n")
                put = houdini.value(
                    STAGE, "[list(_xf('/cameras/cam').ExtractTranslation()), "
                    "_attr('/cameras/cam', 'focalLength'), _attr('/cameras/cam', 'horizontalAperture')]")
                data = self.rig(subject="/world/hero", camera="/cameras/cam",
                                lighting="golden_hour", sun_side=sun_side)
                self.assertEqual(data["camera"]["path"], "/cameras/cam")
                self.assertTrue(data["camera"]["scene_camera"])
                self.assertNotIn("look_cam", houdini.value(STAGE, "_rig('/stage')"))
                self.assertNotIn("/cameras/look_cam",
                                 houdini.value(STAGE, "[str(p.GetPath()) for p in _stg().Traverse()]"))
                self.assertIn("not moved", data["note"])
                # Its place and lens are as they were.
                self.assertEqual(houdini.value(
                    STAGE, "[list(_xf('/cameras/cam').ExtractTranslation()), "
                    "_attr('/cameras/cam', 'focalLength'), _attr('/cameras/cam', 'horizontalAperture')]"),
                    put)
                # The key is off that camera's axis as the rig says and as the scene measures.
                angle = houdini.value(STAGE + SUN_AXIS, "_axis_angle(_sun(), '/cameras/cam')")
                self.assertAlmostEqual(angle, data["key_light"]["angle_from_camera_deg"], delta=1.0)
                self.assertTrue(45.0 <= angle <= 150.0, angle)
                measured = self.camera(self.shot(subject="/world/hero"), "/cameras/cam")["lights"][0]
                self.assertAlmostEqual(measured["angle_from_camera_deg"], angle, delta=0.5)
                self.assertEqual(measured["side_of_picture"], sun_side)
                # Renders and captures go through it.
                self.assertEqual(houdini.value(
                    STAGE, "[str(t) for p in _stg().Traverse() if p.IsA(UsdRender.Settings) "
                    "for t in UsdRender.Settings(p).GetCameraRel().GetTargets()]"),
                    ["/cameras/cam"])
                self.assertEqual(self.shot(subject="/world/hero")["capture_camera"], "/cameras/cam")

    def test_without_a_camera_each_of_the_scene_s_cameras_is_named_with_the_key_s_angle(self):
        houdini.value(CLEAR + HERO + CAMERA_STAGE + "cam.setDisplayFlag(True)\n")
        data = self.rig(subject="/world/hero", lighting="golden_hour")
        self.assertIn("/cameras/look_cam", houdini.value(
            STAGE, "[str(p.GetPath()) for p in _stg().Traverse()]"))
        (named,) = data["scene_cameras"]
        self.assertEqual(named["path"], "/cameras/cam")
        self.assertFalse(named["chosen"])
        self.assertIn("/cameras/cam", data["note"])
        self.assertIn("camera=<its path>", data["note"])
        # What the rig says of the scene's camera is what the check measures.
        shot = self.shot(subject="/world/hero")
        measured = self.camera(shot, "/cameras/cam")["lights"][0]
        self.assertAlmostEqual(measured["angle_from_camera_deg"],
                               named["key_angle_from_camera_deg"], delta=0.5)
        self.assertEqual(measured["side_of_picture"], named["side_of_picture"])
        # The rig's own camera, which the render goes through, is not what the scene had.
        self.assertEqual(shot["render_camera"], "/cameras/look_cam")
        # A rig's camera is not the scene's: it cannot be named.
        reply = houdini.execute("workflow.setup_look_rig", {
            "subject": "/world/hero", "camera": "/cameras/look_cam"})
        self.assertNotEqual(reply.get("status"), "success")
        self.assertIn("camera the look rig made", str(reply))
        reply = houdini.execute("workflow.setup_look_rig", {
            "subject": "/world/hero", "camera": "/world/hero"})
        self.assertNotEqual(reply.get("status"), "success")
        self.assertIn("not a camera of the scene", str(reply))
        self.assertIn("/cameras/cam", str(reply))

    def test_the_rig_lights_for_an_obj_camera_and_leaves_it_alone(self):
        houdini.value(CLEAR + TOWER + "cam = obj.createNode('cam', 'cam'); "
                      "cam.parmTuple('t').set((20, 1.6, 70)); cam.parmTuple('r').set((0, 15, 0))\n")
        put = houdini.value("[list(hou.node('/obj/cam').worldTransform().asTuple()), "
                            "hou.node('/obj/cam').evalParm('focal')]")
        data = self.rig(subject="/obj/tower", camera="/obj/cam", lighting="afternoon")
        self.assertEqual(data["camera"]["path"], "/obj/cam")
        self.assertNotIn("look_cam", houdini.value(OBJ, "_rig('/obj')"))
        self.assertEqual(houdini.value("[list(hou.node('/obj/cam').worldTransform().asTuple()), "
                                       "hou.node('/obj/cam').evalParm('focal')]"), put)
        measured = self.camera(self.shot(subject="/obj/tower"), "/obj/cam")["lights"]
        sun = next(one for one in measured if one["light"] == "/obj/look_sun")
        self.assertAlmostEqual(sun["angle_from_camera_deg"], data["key_light"]["angle_from_camera_deg"],
                               delta=1.0)
        self.assertTrue(45.0 <= sun["angle_from_camera_deg"] <= 150.0)
        self.assertTrue(self.shot(subject="/obj/tower")["cameras"][0]["captures_through"])
        # Another side of the subject is another view: the key follows the camera.
        houdini.value("c = hou.node('/obj/cam'); c.parmTuple('t').set((-60, 1.6, -40)); "
                      "c.parmTuple('r').set((0, 235, 0))")
        again = self.rig(subject="/obj/tower", camera="/obj/cam", lighting="afternoon")
        moved = next(one for one in self.camera(self.shot(subject="/obj/tower"), "/obj/cam")["lights"]
                     if one["light"] == "/obj/look_sun")
        self.assertAlmostEqual(moved["angle_from_camera_deg"],
                               again["key_light"]["angle_from_camera_deg"], delta=1.0)

    def test_the_scenes_the_model_left_say_the_angle_that_was_there(self):
        for name, camera, angle, side in (
                ("shot_golden_hour-2.hip", "/cameras/cam", 20.0, "left"),
                ("shot_golden_hour-2.hip", "/cameras/look_cam", 45.0, "left"),
                ("shot_golden_hour-1.hip", "/cameras/cam", 160.0, "right"),
                ("shot_golden_hour-1.hip", "/cameras/look_cam", 135.0, "right")):
            path = EVAL_RUN / name
            if not path.exists():
                self.skipTest("the saved eval scenes are not here")
            with self.subTest(scene=name, camera=camera):
                houdini.value("from houdini_copilot import guard\n"
                              "with guard.trusted():\n"
                              f"    hou.hipFile.load({str(path)!r}, suppress_save_prompt=True, "
                              "ignore_load_warnings=True)\n")
                one = self.camera(self.shot(subject="/world/hero"), camera)["lights"][0]
                self.assertAlmostEqual(one["angle_from_camera_deg"], angle, delta=1.0)
                self.assertEqual(one["side_of_picture"], side)


# A box with a smaller sphere inside it, the sphere moving along X with time.
INSIDE = ("obj = hou.node('/obj')\n"
          "g = obj.createNode('geo', 'shell')\n"
          "box = g.createNode('box'); box.parmTuple('size').set((2, 1, 3))\n"
          "ball = g.createNode('sphere'); ball.parmTuple('rad').set((0.4, 0.4, 0.4))\n"
          "ball.parm('type').set(2); ball.parm('tx').setExpression('$FF*0.05-0.5')\n"
          "red = g.createNode('color'); red.setInput(0, ball); red.parmTuple('color').set((1, 0.2, 0.2))\n"
          "both = g.createNode('merge'); both.setInput(0, box); both.setInput(1, red)\n"
          "both.setDisplayFlag(True)\n")


class ViewModes(unittest.TestCase):
    """workflow.capture_views: the shading modes, a contact sheet of directions
    and a strip of frames, each a real OpenGL render in a child hython. The
    pictures are read inside Houdini, where Pillow is."""

    def views(self, folder: str, name: str, **args) -> dict:
        reply = houdini.execute("workflow.capture_views",
                                {"output_path": f"{folder}/{name}.jpg", **args}, timeout=170)
        self.assertEqual(reply.get("status"), "success", str(reply)[:900])
        return reply["data"]

    def pixels(self, data: dict, expression: str):
        return houdini.value(
            "from PIL import Image, ImageChops\n"
            f"img = Image.open({data['output_path']!r}).convert('RGB')\n", expression)

    def test_a_sheet_of_directions_is_one_labelled_image(self):
        houdini.value(CLEAR + INSIDE)
        with tempfile.TemporaryDirectory() as folder:
            data = self.views(folder, "sides", views="front,right,top,three_quarter")
            self.assertEqual([one["view"] for one in data["views"]],
                             ["front", "right", "top", "three quarter"])
            self.assertTrue(all(one["covered"] > 0.1 for one in data["views"]), data["views"])
            # 2 columns of 4: two label bands and two rows of pictures.
            self.assertEqual(self.pixels(data, "list(img.size)"), [1280, 2 * (360 + 26)])
            self.assertTrue(data["image_base64"])

    def test_xray_shows_the_part_inside_and_a_plain_render_does_not(self):
        houdini.value(CLEAR + INSIDE)
        count = ("sum(1 for x in range(img.width) for y in range(26, img.height) "
                 "if img.getpixel((x, y))[0] > 150 and img.getpixel((x, y))[1] < 140 "
                 "and img.getpixel((x, y))[2] < 140)")
        with tempfile.TemporaryDirectory() as folder:
            hidden = self.pixels(self.views(folder, "solid", views="front", shading="solid"), count)
            seen = self.pixels(self.views(folder, "xray", views="front", shading="xray"), count)
            self.assertLess(hidden, 50)
            self.assertGreater(seen, 800)

    def test_wireframe_draws_edges_not_faces(self):
        houdini.value(CLEAR + INSIDE)
        with tempfile.TemporaryDirectory() as folder:
            data = self.views(folder, "wire", views="three_quarter", shading="wireframe")
            filled = self.pixels(
                data, "sum(1 for x in range(0, img.width, 4) for y in range(0, img.height, 4) "
                      "if img.getpixel((x, y)) != img.getpixel((2, 2))) / "
                      "((img.width // 4) * (img.height // 4))")
            self.assertTrue(0.005 < filled < 0.2, filled)   # a solid fill covers about 0.3

    def test_a_strip_of_frames_holds_one_camera_so_the_motion_shows(self):
        houdini.value(CLEAR + INSIDE)
        with tempfile.TemporaryDirectory() as folder:
            data = self.views(folder, "strip", frames="1-49", frame_count=3, shading="xray")
            self.assertEqual([one["view"] for one in data["views"]],
                             ["frame 1", "frame 25", "frame 49"])
            self.assertEqual(houdini.value("hou.frame()"), 1.0)         # the frame is put back
            # The same box in the same place in every frame; only the ball has moved.
            moved = self.pixels(
                data, "ImageChops.difference(img.crop((0, 26, 640, 386)), "
                      "img.crop((1280, 26, 1920, 386))).getbbox() is not None")
            same = self.pixels(data, "img.getpixel((40, 40)) == img.getpixel((1320, 40))")
            self.assertTrue(moved)
            self.assertTrue(same)

    def test_a_stage_is_captured_too_and_nonsense_is_refused(self):
        houdini.value(CLEAR + HERO)
        with tempfile.TemporaryDirectory() as folder:
            data = self.views(folder, "stage", views="front,top", shading="xray")
            self.assertTrue(all(one["covered"] > 0 for one in data["views"]), data["views"])
            self.assertIn("USD stage", data["note"])
            reply = houdini.execute("workflow.capture_views",
                                    {"output_path": f"{folder}/x.jpg", "shading": "glossy"})
            self.assertNotEqual(reply.get("status"), "success")
            self.assertIn("xray", str(reply))


if __name__ == "__main__":
    unittest.main()
