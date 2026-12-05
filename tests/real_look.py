"""setup_look_rig against a real, windowless Houdini: the camera it places
sees the subject with the lens the shot calls for, the key light comes from
the side it says, what the scene already has is kept, a second call replaces
the first, and a capture through the rig is exposed. Needs hython.

    .venv/Scripts/python.exe tests/real_look.py
"""

from __future__ import annotations

import math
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
def _inside(path, lo, hi):
    p = _where(hou.node(path))
    return all(lo[i] < p[i] < hi[i] for i in range(3))
"""

STAGE = OBJ + """
from pxr import Usd, UsdGeom, UsdLux, UsdRender, Gf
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
def _usd_cam():
    return list(_xf('/cameras/look_cam').ExtractTranslation())
def _usd_range(path):
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_])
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
        self.assertEqual([light["kind"] for light in data["lights"]], ["sun", "sky"])
        self.assertAlmostEqual(
            data["lights"][0]["intensity"],
            houdini.value(OBJ, "hou.node('/obj/look_sun').evalParm('light_intensity')"), delta=1e-3)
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
        self.assertIn("in the air", data["subject_stands_on"])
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
        self.assertGreater(data["haze_density_per_m"], 0.0)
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
            self.assertLessEqual(houdini.value(OBJ, "_in_view('/obj/tower')"), 0.93, slope)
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
        # A chair in a closed room 5 by 3 by 6 metres.
        houdini.value(
            CLEAR + "obj = hou.node('/obj')\n"
            "room = obj.createNode('geo', 'room'); room.parm('ty').set(1.5)\n"
            "room.createNode('box').parmTuple('size').set((5, 3, 6))\n"
            "chair = obj.createNode('geo', 'chair'); chair.parm('ty').set(0.45)\n"
            "chair.createNode('box').parmTuple('size').set((0.5, 0.9, 0.5))\n")
        data = self.rig(subject="/obj/chair")
        self.assertIn("enclosed", data["note"])
        self.assertEqual((data["lighting"], data["ground_added"]), ("studio", False))
        room = "(-2.5, 0, -3), (2.5, 3, 3)"
        for node in ("look_cam", "look_key", "look_fill", "look_rim"):
            self.assertTrue(houdini.value(OBJ, f"_inside('/obj/{node}', {room})"), node)
        self.assertLessEqual(houdini.value(OBJ, "_in_view('/obj/chair')"), 0.65)
        self.assertLess(data["camera"]["focal_mm"], 90.0)
        with tempfile.TemporaryDirectory() as folder:
            stats = self.capture(folder, "room")["stats"]
        self.assertGreater(stats["luminance_p5_p50_p95"][2], 0.15, stats)   # not a black frame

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
        self.assertEqual(len(data["subject"]), 12)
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
        data = self.rig(subject="/obj/car", shot="action")
        self.assertIn("moves over frames 1 to 240", data["note"])
        self.assertGreater(data["subject_size_m"][0], 100.0)
        for frame in (1, 120, 240):
            self.assertLessEqual(
                houdini.value(OBJ + f"hou.setFrame({frame})\n", "_in_view('/obj/car')"), 0.8, frame)
        houdini.value("hou.setFrame(1)", "1")
        still = self.rig(subject="/obj/tower")
        self.assertNotIn("moves over", still["note"])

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
            scene(folder, 1.0, "Z")
            self.refused("Z-up", subject="/world/person")
            self.assertEqual(houdini.value(STAGE, "_rig('/stage')"), [])

    def test_wrong_arguments_and_an_empty_scene_are_clear_errors(self):
        houdini.value(CLEAR)
        self.refused("Nothing is displayed")
        houdini.value("hou.node('/obj').createNode('geo', 'box').createNode('box')", "1")
        for text, args in (("Unknown shot", {"shot": "selfie"}),
                           ("Unknown lighting", {"lighting": "disco"}),
                           ("sun_side is left or right", {"sun_side": "banana"}),
                           ("view_from is a number", {"view_from": "north"}),
                           ("No node at /obj/nothing", {"subject": "/obj/nothing"})):
            self.refused(text, **args)
        self.assertEqual(houdini.value(OBJ, "_rig('/obj')"), [])
        # A hidden subject is framed, and said to be hidden.
        houdini.value("hou.node('/obj/box').setDisplayFlag(False)\n"
                      "hou.node('/obj').createNode('geo', 'other').createNode('sphere')", "1")
        data = self.rig(subject="/obj/box")
        self.assertIn("hidden", data["note"])


if __name__ == "__main__":
    unittest.main()
