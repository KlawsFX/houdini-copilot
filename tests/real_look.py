"""setup_look_rig against a real, windowless Houdini: the camera it places
sees the subject with the lens the shot calls for, the key light comes from
the side it says, a second call replaces the first, and a capture through
the rig is exposed. Needs hython.

    .venv/Scripts/python.exe tests/real_look.py
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import headless  # noqa: E402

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
"""

STAGE = OBJ + """
from pxr import Usd, UsdGeom, Gf
def _stg():
    return hou.node('/stage').displayNode().stage()
def _xf(path):
    return UsdGeom.Xformable(_stg().GetPrimAtPath(path)).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
def _dir(path):
    v = _xf(path).TransformDir(Gf.Vec3d(0, 0, -1)); return v / v.GetLength()
def _attr(path, name):
    return _stg().GetPrimAtPath(path).GetAttribute(name).Get()
def _sun():
    return next(str(p.GetPath()) for p in _stg().Traverse() if p.GetTypeName() == 'DistantLight')
def _usd_off_axis():
    a, b = _dir(_sun()), _dir('/cameras/look_cam')
    return math.degrees(math.acos((a[0] * b[0] + a[2] * b[2]) / (math.hypot(a[0], a[2]) * math.hypot(b[0], b[2]))))
def _usd_elevation():
    return math.degrees(math.asin(-_dir(_sun())[1]))
def _usd_distance(path):
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_])
    centre = cache.ComputeWorldBound(_stg().GetPrimAtPath(path)).ComputeAlignedRange().GetMidpoint()
    return (_xf('/cameras/look_cam').ExtractTranslation() - centre).GetLength()
def _fog_holds_camera_and(path):
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])
    points = [_xf('/cameras/look_cam').ExtractTranslation(), _xf(path).ExtractTranslation()]
    for prim in _stg().Traverse():
        if prim.GetAttribute('primvars:karma:object:volumeuniformdensity'):
            box = cache.ComputeWorldBound(prim).ComputeAlignedRange()
            if all(all(box.GetMin()[i] <= pt[i] <= box.GetMax()[i] for i in range(3)) for pt in points):
                return True
    return False
"""

HERO = ("stage = hou.node('/stage')\n"
        "ground = stage.createNode('cube', 'ground'); ground.parm('primpath').set('/world/ground')\n"
        "ground.parm('size').set(1); ground.parmTuple('s').set((60, 0.2, 60)); ground.parm('ty').set(-0.1)\n"
        "hero = stage.createNode('sphere', 'hero'); hero.setInput(0, ground)\n"
        "hero.parm('primpath').set('/world/hero'); hero.parm('radius').set(1); hero.parm('ty').set(1)\n"
        "hero.setDisplayFlag(True)\n")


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
        self.assertEqual(reply.get("status"), "success", str(reply)[:600])
        return reply["data"]

    def capture(self, folder: str, name: str) -> dict:
        reply = houdini.execute("viewport.capture_screenshot",
                                {"output_path": f"{folder}/{name}.png", "look": True}, timeout=150)
        self.assertEqual(reply.get("status"), "success", str(reply)[:600])
        return reply["data"]

    def test_a_tower_is_shot_from_the_ground_looking_up(self):
        houdini.value(
            CLEAR + "obj = hou.node('/obj')\n"
            "tower = obj.createNode('geo', 'tower'); tower.parm('ty').set(15)\n"
            "tower.createNode('box').parmTuple('size').set((8, 30, 8))\n"
            "obj.createNode('geo', 'ground').createNode('grid').parmTuple('size').set((400, 400))\n")
        data = self.rig(subject="/obj/tower")
        self.assertEqual((data["context"], data["shot"], data["ground_added"]),
                         ("obj", "huge", False))
        self.assertEqual(houdini.value(OBJ, "_errors()"), [])
        self.assertEqual(houdini.value(OBJ, "_rig('/obj')"), ["look_cam", "look_sky", "look_sun"])
        # A photographer on the ground: wide lens, at standing height.
        lens = houdini.value(OBJ, "36.0 * _cam().evalParm('focal') / _cam().evalParm('aperture')")
        self.assertTrue(22 <= lens <= 38, lens)
        self.assertTrue(0.9 <= houdini.value(OBJ, "_where(_cam())[1]") <= 1.8)
        # All of the tower is in frame, and fills most of it.
        fills = houdini.value(OBJ, "_in_view('/obj/tower')")
        self.assertTrue(0.8 <= fills <= 0.93, fills)
        self.assertAlmostEqual(fills, data["camera"]["subject_fills_frame"], delta=0.02)
        # Focus is the measured distance.
        distance = houdini.value(OBJ, "_centre_distance('/obj/tower')")
        self.assertAlmostEqual(houdini.value(OBJ, "_cam().evalParm('focus')"), distance,
                               delta=0.01 * distance)
        # The sun comes from the side the reply says, never from the camera.
        self.assertAlmostEqual(houdini.value(OBJ, "_off_axis('/obj/look_sun')"),
                               data["key_light"]["angle_from_camera_deg"], delta=1.0)
        self.assertAlmostEqual(houdini.value(OBJ, "_elevation('/obj/look_sun')"),
                               data["key_light"]["altitude_deg"], delta=1.0)
        # The other side, and a second call replaces the rig.
        other = self.rig(subject="/obj/tower", sun_side="right", lighting="midday")
        self.assertNotAlmostEqual(other["key_light"]["solar_azimuth"],
                                  data["key_light"]["solar_azimuth"], delta=5.0)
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

    def test_a_small_object_alone_gets_a_studio_and_a_ground(self):
        houdini.value(
            CLEAR + "cup = hou.node('/obj').createNode('geo', 'cup'); cup.parm('ty').set(0.15)\n"
            "tube = cup.createNode('tube'); tube.parm('type').set('poly'); tube.parm('cap').set(1)\n"
            "tube.parmTuple('rad').set((0.1, 0.1)); tube.parm('height').set(0.3)\n")
        data = self.rig()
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
        with tempfile.TemporaryDirectory() as folder:
            shot = self.capture(folder, "cup")
        stats = shot["stats"]
        self.assertGreater(stats["luminance_p5_p50_p95"][2], 0.25, stats)
        self.assertLess(stats["clipped_white"], 0.2, stats)
        # Asked for no ground: none is made.
        data = self.rig(ground="no")
        self.assertFalse(data["ground_added"])
        self.assertNotIn("look_ground", houdini.value(OBJ, "_rig('/obj')"))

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
        # Golden hour: a low sun three-quarters behind the subject.
        self.assertTrue(2 <= houdini.value(STAGE, "_usd_elevation()") <= 8)
        self.assertAlmostEqual(houdini.value(STAGE, "_usd_off_axis()"), 135.0, delta=2.0)
        # The lens is set, focused on the hero, with depth of field and blur on.
        distance = houdini.value(STAGE, "_usd_distance('/world/hero')")
        self.assertAlmostEqual(houdini.value(STAGE, "_attr('/cameras/look_cam', 'focusDistance')"),
                               distance, delta=0.01 * distance)
        self.assertGreater(houdini.value(STAGE, "_attr('/cameras/look_cam', 'fStop')"), 0.0)
        # USD keeps lens lengths in tenths of a scene unit: 40 mm is 4.0 here.
        self.assertAlmostEqual(houdini.value(STAGE, "_attr('/cameras/look_cam', 'focalLength')")
                               / houdini.value(STAGE, "_attr('/cameras/look_cam', 'horizontalAperture')"),
                               40.0 / 36.0, delta=0.01)
        self.assertLess(houdini.value(STAGE, "_attr('/cameras/look_cam', 'shutter:open')"), 0.0)
        self.assertTrue(houdini.value(STAGE, "_fog_holds_camera_and('/world/hero')"))
        self.assertEqual(houdini.value(STAGE, "hou.node('/stage/look_render').evalParm('camera')"),
                         "/cameras/look_cam")
        with tempfile.TemporaryDirectory() as folder:
            shot = self.capture(folder, "hero")
            self.assertIn("camera /cameras/look_cam", shot["note"])
            self.assertIn("fog and haze", shot["note"])
            self.assertGreater(shot["stats"]["covered"], 0.3, shot["stats"])
            # Studio lights instead: the sky goes, three rectangles come.
            data = self.rig(subject="/world/hero", lighting="studio")
            self.assertEqual(houdini.value(STAGE, "_rig('/stage')"),
                             ["look_ambient", "look_cam", "look_fill", "look_key", "look_render",
                              "look_rim"])
            self.assertEqual(houdini.value(STAGE, "_errors()"), [])
            studio = self.capture(folder, "studio")
        self.assertGreater(studio["stats"]["luminance_p5_p50_p95"][2], 0.25, studio["stats"])
        self.assertLess(studio["stats"]["clipped_white"], 0.2, studio["stats"])

    def test_the_camera_stands_on_the_hillside_not_under_it(self):
        # A tower on a slope that rises towards the camera's side: the camera
        # is 1.4 m above the ground where it stands, not above the tower's base.
        houdini.value(
            CLEAR + "hill = hou.node('/obj').createNode('geo', 'hill')\n"
            "grid = hill.createNode('grid'); grid.parmTuple('size').set((200, 200))\n"
            "grid.parm('rows').set(50); grid.parm('cols').set(50)\n"
            "lift = hill.createNode('attribwrangle'); lift.setInput(0, grid)\n"
            "lift.parm('snippet').set('@P.y = (@P.z + 100) * 0.2;')\n"
            "lift.setDisplayFlag(True); lift.setRenderFlag(True)\n"
            "tower = hou.node('/obj').createNode('geo', 'tower'); tower.parm('ty').set(34)\n"
            "tower.createNode('box').parmTuple('size').set((8, 30, 8))\n")
        data = self.rig(subject="/obj/tower", view_from=0.0)
        self.assertEqual(data["shot"], "huge")
        self.assertEqual(houdini.value(OBJ, "_errors()"), [])
        x, y, z = houdini.value(OBJ, "list(_where(_cam()))")
        self.assertGreater(z, 10.0)                             # uphill of the tower
        self.assertAlmostEqual(y, (z + 100) * 0.2 + 1.4, delta=0.15)
        self.assertAlmostEqual(data["camera"]["height_above_ground_m"], 1.4, delta=0.01)
        self.assertLessEqual(houdini.value(OBJ, "_in_view('/obj/tower')"), 0.93)

    def test_wrong_arguments_and_an_empty_scene_are_clear_errors(self):
        houdini.value(CLEAR)
        for args, text in (({}, "Nothing is displayed"),
                           ({"shot": "selfie"}, "Unknown shot"),
                           ({"lighting": "disco"}, "Unknown lighting")):
            reply = houdini.execute("workflow.setup_look_rig", args, timeout=60)
            self.assertNotEqual(reply.get("status"), "success", args)
            self.assertIn(text, str(reply))
        houdini.value("hou.node('/obj').createNode('geo', 'box').createNode('box')", "1")
        reply = houdini.execute("workflow.setup_look_rig", {"subject": "/obj/nothing"}, timeout=60)
        self.assertNotEqual(reply.get("status"), "success")
        self.assertIn("No node at /obj/nothing", str(reply))


if __name__ == "__main__":
    unittest.main()
