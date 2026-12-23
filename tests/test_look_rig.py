"""The numbers setup_look_rig builds from: lens by subject size, a camera
that holds the whole subject, a sun placed relative to that camera. No
Houdini needed.

    .venv/Scripts/python.exe -m unittest tests.test_look_rig -v
"""

from __future__ import annotations

import importlib.util
import math
import os
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())  # never the real one
_spec = importlib.util.spec_from_file_location(
    "look_rig", ROOT / "houdini" / "scripts" / "python" / "houdini_copilot_bridge" / "look_rig.py")
look_rig = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(look_rig)

BOXES = {
    "tower": ((-4.0, 0.0, -4.0), (4.0, 30.0, 4.0)),
    "cup": ((-0.04, 0.0, -0.04), (0.04, 0.1, 0.04)),
    "car": ((-0.9, 0.0, -2.2), (0.9, 1.4, 2.2)),
    "valley": ((-900.0, 0.0, -700.0), (900.0, 240.0, 700.0)),
    "off_origin": ((120.0, 15.0, -64.0), (123.0, 17.0, -60.0)),
}
PERSON = ((-0.25, 0.0, -0.15), (0.25, 1.8, 0.15))
EYE_SHOTS = [name for name, spec in look_rig.SHOTS.items() if spec["height"][0] == "eye"]


class ShotBySize(unittest.TestCase):
    def test_the_shot_follows_the_subject_s_size(self):
        for size, shot in (((0.08, 0.1, 0.08), "macro"), ((0.4, 0.3, 0.4), "product"),
                           ((1.8, 1.4, 4.4), "medium"), ((8, 30, 8), "huge"),
                           ((40, 6, 60), "environment"), ((1800, 240, 1400), "establishing")):
            self.assertEqual(look_rig.pick_shot(size), shot, size)

    def test_every_shot_names_a_known_lighting(self):
        for name, spec in look_rig.SHOTS.items():
            self.assertIn(spec["lighting"], look_rig.LIGHTING, name)

    def test_the_table_is_what_a_photographer_would_pick(self):
        shots = look_rig.SHOTS
        for name in ("establishing", "environment", "huge", "action"):   # wide, and sharp
            self.assertTrue(18.0 <= shots[name]["focal"] <= 35.0, name)
            self.assertGreaterEqual(shots[name]["fstop"], 5.6, name)
        for name in ("portrait", "product", "macro"):                   # long
            self.assertTrue(70.0 <= shots[name]["focal"] <= 135.0, name)
        self.assertTrue(35.0 <= shots["medium"]["focal"] <= 60.0)
        self.assertLessEqual(shots["portrait"]["fstop"], 2.8)           # a soft background
        for name in ("product", "macro"):                               # all of it sharp
            self.assertGreaterEqual(shots[name]["fstop"], 8.0, name)
        for name in EYE_SHOTS:                                          # a person holds it
            self.assertTrue(0.3 <= shots[name]["height"][1] <= 1.8, name)
        for name, spec in shots.items():
            self.assertTrue(0.5 <= spec["fill"] <= 0.92, name)


class CameraPlacement(unittest.TestCase):
    def test_the_framed_subject_is_in_frame_for_every_shot_and_side(self):
        for name, (lo, hi) in BOXES.items():
            for shot, spec in look_rig.SHOTS.items():
                for side in (-140.0, 0.0, 25.0, 90.0):
                    camera = look_rig.place_camera(lo, hi, shot, side)
                    framed = look_rig.framed_box(lo, hi, shot)[:2]
                    extent, near, _ = look_rig.frame_extent(
                        camera["position"], camera["target"], *framed, camera["focal"])
                    label = (name, shot, side)
                    self.assertLessEqual(extent, spec["fill"] + 1e-3, label)
                    self.assertAlmostEqual(camera["fills"], extent, places=6, msg=label)
                    # And as near as the shot allows. A standing person looking
                    # down at something far smaller cannot fill the frame, and
                    # no camera stands inside the subject's footprint.
                    rule, amount = spec["height"]
                    footprint = math.hypot(hi[0] - lo[0], hi[2] - lo[2]) / 2.0
                    flat = math.hypot(camera["position"][0] - camera["target"][0],
                                      camera["position"][2] - camera["target"][2])
                    self.assertGreater(flat, footprint, label)
                    if (rule != "eye" or hi[1] - lo[1] >= 2 * amount) and flat > footprint * 1.06:
                        self.assertGreater(extent, spec["fill"] * 0.9, label)
                    self.assertGreater(near, 0.0, label)                    # camera is outside it
                    self.assertGreater(near, camera["near"], label)         # nothing clipped

    def test_the_rotation_points_the_camera_at_the_subject(self):
        for lo, hi in BOXES.values():
            camera = look_rig.place_camera(lo, hi, "medium", 60.0)
            rx, ry = (math.radians(v) for v in camera["rotate"][:2])
            # Houdini: -Z pitched about X, then turned about Y.
            forward = (-math.sin(ry) * math.cos(rx), math.sin(rx), -math.cos(ry) * math.cos(rx))
            wanted = look_rig._unit(look_rig._sub(camera["target"], camera["position"]))
            for a, b in zip(forward, wanted):
                self.assertAlmostEqual(a, b, places=6)

    def test_a_huge_subject_is_seen_from_the_ground_with_a_wide_lens(self):
        lo, hi = BOXES["tower"]
        camera = look_rig.place_camera(lo, hi, "huge")
        self.assertAlmostEqual(camera["height_above_ground"], 1.4, places=6)
        self.assertTrue(24 <= camera["focal"] <= 35)
        self.assertGreater(camera["rotate"][0], 5.0)            # it looks up
        centre = (0.0, 15.0, 0.0)
        distance = math.dist(camera["position"], centre)
        self.assertAlmostEqual(camera["focus"], distance, places=6)

    def test_a_product_is_seen_from_slightly_above_with_a_long_lens(self):
        lo, hi = BOXES["cup"]
        camera = look_rig.place_camera(lo, hi, "product")
        self.assertAlmostEqual(camera["rotate"][0], -15.0, places=4)
        self.assertTrue(85 <= camera["focal"] <= 100)

    def test_a_portrait_is_head_and_shoulders_from_a_few_metres(self):
        lo, hi = PERSON
        camera = look_rig.place_camera(lo, hi, "portrait")
        self.assertIn("head and shoulders", camera["framing"])
        self.assertTrue(1.5 <= camera["distance"] <= 4.0, camera["distance"])
        self.assertTrue(1.55 <= camera["position"][1] <= 1.75)       # at the eyes
        self.assertTrue(camera["target"][1] > 1.4)
        self.assertEqual(camera["fstop"], 2.2)
        # Focus on the near face, not on the middle of the head.
        self.assertLess(camera["focus"], camera["distance"])
        self.assertGreater(camera["focus"], camera["distance"] - 0.35)
        # A bust, or a car, is framed whole.
        self.assertEqual(look_rig.place_camera(*BOXES["car"], "portrait")["framing"],
                         "the whole subject")

    def test_a_medium_shot_of_something_tall_is_held_at_head_height(self):
        car = look_rig.place_camera(*BOXES["car"], "medium")
        self.assertAlmostEqual(car["position"][1], 0.6 * 1.4, places=6)
        tree = look_rig.place_camera((-3.0, 0.0, -3.0), (3.0, 9.9, 3.0), "medium")
        self.assertAlmostEqual(tree["position"][1], 1.7, places=6)

    def test_the_side_the_camera_stands_on(self):
        lo, hi = BOXES["car"]
        front = look_rig.place_camera(lo, hi, "medium", 0.0)["position"]
        right = look_rig.place_camera(lo, hi, "medium", 90.0)["position"]
        self.assertGreater(front[2], hi[2])
        self.assertAlmostEqual(front[0], 0.0, places=6)
        self.assertGreater(right[0], hi[0])
        self.assertAlmostEqual(right[2], 0.0, places=6)

    def test_a_big_subject_is_sharp_all_through_and_a_portrait_is_not(self):
        lo, hi = BOXES["tower"]
        camera = look_rig.place_camera(lo, hi, "huge")
        _, near, far = look_rig.frame_extent(camera["position"], camera["target"], lo, hi,
                                             camera["focal"])
        self.assertLessEqual(camera["sharp_from"], near)
        self.assertGreaterEqual(camera["sharp_to"], far)
        # A long lens close to a deep subject at its usual stop would leave
        # the far end soft: it is stopped down until all of it is sharp.
        lo, hi = (-1.0, 0.0, -9.0), (1.0, 2.0, 9.0)
        truck = look_rig.place_camera(lo, hi, "medium", 0.0, focal=120.0)
        _, near, far = look_rig.frame_extent(truck["position"], truck["target"], lo, hi, 120.0)
        self.assertGreater(truck["fstop"], look_rig.SHOTS["medium"]["fstop"])
        self.assertLessEqual(truck["sharp_from"], near)
        self.assertGreaterEqual(truck["sharp_to"], far)
        # A small thing shot close is sharp front to back as well.
        lo, hi = (-0.02, 0.0, -0.02), (0.02, 0.03, 0.02)
        ring = look_rig.place_camera(lo, hi, "macro")
        _, near, far = look_rig.frame_extent(ring["position"], ring["target"], lo, hi,
                                             ring["focal"])
        self.assertGreaterEqual(ring["fstop"], 16.0)
        self.assertGreater((min(ring["sharp_to"], far) - max(ring["sharp_from"], near))
                           / (far - near), 0.15)      # this close, no lens holds more

    def test_an_asked_for_lens_and_stop_are_kept(self):
        lo, hi = BOXES["car"]
        camera = look_rig.place_camera(lo, hi, "medium", focal=65.0, fstop=2.8)
        self.assertEqual((camera["focal"], camera["fstop"]), (65.0, 2.8))


class Ground(unittest.TestCase):
    def test_the_camera_stands_on_the_ground_under_it_however_steep(self):
        lo, hi = BOXES["tower"]
        for slope in (0.0, 0.2, 1.0, 2.0, -0.5):
            def ground(x, z, slope=slope):
                return z * slope
            for shot in EYE_SHOTS:
                camera = look_rig.place_camera(lo, hi, shot, 0.0, ground_at=ground)
                x, y, z = camera["position"]
                eye = look_rig.SHOTS[shot]["height"][1]
                label = (slope, shot)
                self.assertAlmostEqual(y, ground(x, z) + eye, places=6, msg=label)
                self.assertAlmostEqual(camera["height_above_ground"], eye, places=6, msg=label)
                self.assertAlmostEqual(camera["ground_under_camera"], ground(x, z), places=6)
                extent = look_rig.frame_extent(camera["position"], camera["target"], lo, hi,
                                               camera["focal"])[0]
                self.assertLessEqual(extent, look_rig.SHOTS[shot]["fill"] + 1e-3, label)

    def test_where_there_is_no_ground_the_height_is_unknown(self):
        camera = look_rig.place_camera(*BOXES["tower"], "huge", ground_at=lambda x, z: None)
        self.assertIsNone(camera["height_above_ground"])
        self.assertIsNone(camera["ground_under_camera"])

    def test_a_subject_in_the_air_is_seen_from_its_own_height(self):
        lo, hi = (-15.0, 2000.0, -17.0), (15.0, 2010.0, 17.0)
        camera = look_rig.place_camera(lo, hi, "environment", airborne=True)
        self.assertAlmostEqual(camera["position"][1], 2005.0, places=6)

    def test_what_holds_the_subject_up(self):
        self.assertEqual(look_rig.stands_on([0.0, None, 0.0], 2.0), "ground")
        self.assertEqual(look_rig.stands_on([-0.8], 30.0), "ground")            # sunk into a hill
        self.assertEqual(look_rig.stands_on([40.0, 41.0], 2.0), "air")          # a bird over land
        # With nothing under it, it is alone: wherever in the world it is,
        # since no height is the world's floor.
        self.assertEqual(look_rig.stands_on([None] * 5, 2.0), "nothing")
        self.assertEqual(look_rig.stands_on([None] * 5, 10.0), "nothing")
        self.assertEqual(look_rig.stands_on([2000.0] * 5, 10.0), "air")         # an aircraft over land

class Subject(unittest.TestCase):
    def test_the_ground_is_not_the_subject(self):
        boxes = {"tower": BOXES["tower"], "ground": ((-200.0, 0.0, -200.0), (200.0, 0.0, 200.0))}
        self.assertEqual(look_rig.guess_subject(boxes), ["tower"])

    def test_small_flat_things_belong_to_what_stands(self):
        boxes = {"legs": ((-0.6, 0.0, -0.4), (0.6, 0.7, 0.4)),
                 "top": ((-0.65, 0.7, -0.45), (0.65, 0.73, 0.45)),
                 "floor": ((-5.0, -0.1, -5.0), (5.0, 0.0, 5.0))}
        self.assertEqual(look_rig.guess_subject(boxes), ["legs", "top"])

    def test_a_scene_of_only_flat_things_is_all_subject(self):
        boxes = {"terrain": BOXES["valley"][0:1] + ((900.0, 100.0, 700.0),),
                 "lake": ((-50.0, 1.0, -50.0), (50.0, 1.0, 50.0))}
        self.assertEqual(look_rig.guess_subject(boxes), ["lake", "terrain"])

    def test_sight_points_are_inside_the_subject(self):
        lo, hi = BOXES["car"]
        points = look_rig.sight_points(lo, hi)
        self.assertEqual(len(points), 9)
        for point in points:
            for i in range(3):
                self.assertTrue(lo[i] < point[i] < hi[i])


class ClipPlanes(unittest.TestCase):
    def test_they_hold_the_ground_at_the_camera_s_feet_and_the_far_scene(self):
        scene = ((-1500.0, 0.0, -1500.0), (1500.0, 400.0, 1500.0))
        for name in ("tower", "car", "off_origin"):
            lo, hi = BOXES[name]
            for shot in ("huge", "medium", "environment", "portrait"):
                camera = look_rig.place_camera(lo, hi, shot, scene=scene)
                label = (name, shot)
                # The ground first shows well beyond half the camera's height.
                self.assertLessEqual(camera["near"], camera["height_above_ground"] * 0.5 + 1e-9,
                                     label)
                farthest = max(math.dist(camera["position"], corner)
                               for corner in look_rig._corners(*scene))
                self.assertGreater(camera["far"], farthest, label)
                self.assertGreater(camera["near"], 0.0, label)

    def test_without_a_scene_the_far_plane_is_still_well_behind_the_subject(self):
        for name, (lo, hi) in BOXES.items():
            for shot in look_rig.SHOTS:
                camera = look_rig.place_camera(lo, hi, shot)
                _, _, far = look_rig.frame_extent(camera["position"], camera["target"], lo, hi,
                                                  camera["focal"])
                self.assertGreaterEqual(camera["far"], max(far * 4.0, 100.0), (name, shot))


class Rooms(unittest.TestCase):
    def test_a_wall_close_behind_the_camera_widens_the_lens(self):
        lo, hi = (-0.3, 0.0, -0.3), (0.3, 0.9, 0.3)                # a chair
        free = look_rig.place_camera(lo, hi, "product")
        self.assertGreater(free["distance"], 2.5)
        inside = look_rig.place_camera(lo, hi, "product", max_distance=2.5)
        self.assertLessEqual(math.hypot(inside["position"][0], inside["position"][2]), 2.5 + 1e-6)
        self.assertLess(inside["focal"], free["focal"])
        self.assertGreaterEqual(inside["focal"], look_rig.WIDEST)
        self.assertFalse(inside["cut"])
        self.assertLessEqual(inside["fills"], look_rig.SHOTS["product"]["fill"] + 1e-3)

    def test_a_room_too_small_for_any_lens_says_the_subject_is_cut(self):
        lo, hi = BOXES["car"]
        camera = look_rig.place_camera(lo, hi, "medium", 0.0, max_distance=2.6)
        self.assertEqual(camera["focal"], look_rig.WIDEST)
        self.assertTrue(camera["cut"])
        self.assertGreater(camera["fills"], look_rig.SHOTS["medium"]["fill"])


class SunPlacement(unittest.TestCase):
    def test_the_playbook_s_example(self):
        # A camera looking towards -Z has bearing 0: 150 degrees off is 30, or 330 mirrored.
        self.assertAlmostEqual(look_rig.sun_azimuth(0.0, 150.0), 30.0)
        self.assertAlmostEqual(look_rig.sun_azimuth(0.0, 150.0, mirrored=True), 330.0)

    def test_the_sun_sits_at_the_asked_angle_from_the_camera(self):
        lo, hi = BOXES["car"]
        for side in (0.0, 25.0, 200.0):
            camera = look_rig.place_camera(lo, hi, "medium", side)
            for name, recipe in look_rig.LIGHTING.items():
                if recipe["angle"] is None:
                    continue
                for mirrored in (False, True):
                    azimuth = look_rig.sun_azimuth(camera["bearing"], recipe["angle"], mirrored)
                    towards = look_rig.towards_sun(azimuth, recipe["altitude"])
                    self.assertAlmostEqual(math.degrees(math.asin(towards[1])),
                                           recipe["altitude"], places=5)
                    # The light travels away from the sun. Seen from above, the
                    # angle between that and where the camera looks: 0 is a sun
                    # behind the camera, 180 a sun in its face.
                    travel = (-towards[0], -towards[2])
                    look = (camera["forward"][0], camera["forward"][2])
                    cosine = (travel[0] * look[0] + travel[1] * look[1]) / (
                        math.hypot(*travel) * math.hypot(*look))
                    angle = math.degrees(math.acos(max(-1.0, min(1.0, cosine))))
                    self.assertAlmostEqual(angle, recipe["angle"], places=4, msg=(name, side))

    def test_aim_points_minus_z_along_the_direction(self):
        for direction in ((0.3, -0.5, -0.8), (-1.0, 0.2, 0.4), (0.0, -1.0, 0.001)):
            rx, ry, _ = (math.radians(v) for v in look_rig.aim(direction))
            forward = (-math.sin(ry) * math.cos(rx), math.sin(rx), -math.cos(ry) * math.cos(rx))
            for a, b in zip(forward, look_rig._unit(direction)):
                self.assertAlmostEqual(a, b, places=5)

    def test_the_key_lights_the_side_the_camera_sees_but_not_from_the_camera(self):
        recipes = look_rig.LIGHTING
        for name in ("midday", "afternoon", "golden_hour"):
            self.assertTrue(30.0 <= recipes[name]["angle"] <= 80.0, name)
        self.assertTrue(30.0 <= recipes["night"]["angle"] <= 120.0)
        # Heights a sun has at those hours.
        self.assertGreaterEqual(recipes["midday"]["altitude"], 50.0)
        self.assertTrue(15.0 <= recipes["afternoon"]["altitude"] <= 40.0)
        self.assertTrue(2.0 <= recipes["golden_hour"]["altitude"] <= 10.0)
        # The sky fills the shadows from well under the sun, never over it.
        for name in ("midday", "afternoon", "golden_hour", "night"):
            self.assertTrue(1.0 <= recipes[name]["fill_stops"] <= 3.5, name)
        self.assertTrue(recipes["golden_hour"]["haze"])
        self.assertFalse(recipes["midday"]["haze"] or recipes["studio"]["haze"])

    def test_studio_lights_stand_around_the_subject_outside_it(self):
        for lo, hi in (BOXES["cup"], BOXES["car"], PERSON):
            camera = look_rig.place_camera(lo, hi, "product")
            lights = {light["name"]: light for light in look_rig.studio_lights(camera)}
            self.assertEqual(set(lights), {"key", "fill", "rim"})
            self.assertTrue(30.0 <= lights["key"]["angle_from_camera"] <= 60.0)
            self.assertLessEqual(lights["fill"]["stops"], lights["key"]["stops"] - 1.0)
            self.assertGreater(lights["rim"]["angle_from_camera"], 120.0)
            self.assertGreaterEqual(lights["rim"]["stops"], lights["key"]["stops"])
            self.assertGreater(lights["fill"]["size"], lights["key"]["size"])   # the softer one
            to_camera = look_rig._sub(camera["position"], camera["target"])
            for light in lights.values():       # above the centre, aimed at it, outside it
                offset = look_rig._sub(light["position"], camera["target"])
                self.assertGreater(light["position"][1], camera["target"][1])
                self.assertLess(light["rotate"][0], 0.0)
                self.assertGreater(light["distance"], camera["radius"] * 1.5)
                self.assertAlmostEqual(math.sqrt(look_rig._dot(offset, offset)),
                                       light["distance"], places=6)
                self.assertGreater(light["size"], 0.0)
            # Key and fill on opposite sides of the lens, rim behind the subject.
            def side(light):
                offset = look_rig._sub(light["position"], camera["target"])
                return to_camera[2] * offset[0] - to_camera[0] * offset[2]
            self.assertLess(side(lights["key"]) * side(lights["fill"]), 0.0)
            behind = look_rig._sub(lights["rim"]["position"], camera["target"])
            self.assertLess(behind[0] * to_camera[0] + behind[2] * to_camera[2], 0.0)

    def test_a_light_pulled_in_still_aims_at_the_subject(self):
        camera = look_rig.place_camera(*BOXES["car"], "product")
        key = look_rig.studio_lights(camera)[0]
        near = look_rig.move_light(key, 1.0)
        self.assertAlmostEqual(math.dist(near["position"], camera["target"]), 1.0, places=6)
        for a, b in zip(near["rotate"], key["rotate"]):
            self.assertAlmostEqual(a, b, places=6)

    def test_a_sun_is_never_green_and_a_low_one_is_warmer(self):
        for altitude in (0.0, 4.0, 12.0, 30.0, 50.0, 70.0, 90.0):
            red, green, blue = look_rig.sun_colour(altitude)
            self.assertTrue(red >= green >= blue > 0.0, altitude)
        low, high = look_rig.sun_colour(4.0), look_rig.sun_colour(70.0)
        self.assertLess(low[2], high[2])
        self.assertLess(low[1], high[1])


class Haze(unittest.TestCase):
    def test_haze_takes_about_a_tenth_of_the_light_to_the_subject(self):
        for distance in (2.0, 50.0, 2000.0):
            kept = math.exp(-look_rig.haze_density(distance) * distance)
            self.assertTrue(0.85 <= kept <= 0.93, kept)

    def test_fog_across_a_wide_set_stays_thin_enough_to_see_through(self):
        # Three metres from the subject in a set 400 m across: by the distance
        # alone the far end, and the low sun behind it, would be white.
        density = look_rig.haze_density(3.0, 400.0)
        self.assertLess(density, look_rig.haze_density(3.0))
        self.assertGreaterEqual(math.exp(-density * 400.0), 0.6)
        self.assertGreater(density, 0.0)
        # A set no bigger than the shot is not thinned.
        self.assertEqual(look_rig.haze_density(3.0, 4.0), look_rig.haze_density(3.0))


class KeySide(unittest.TestCase):
    SUNS = [name for name, recipe in look_rig.LIGHTING.items() if recipe["angle"] is not None]

    def sun(self, camera, name, side):
        recipe = look_rig.LIGHTING[name]
        azimuth = look_rig.sun_azimuth(camera["bearing"], recipe["angle"], mirrored=side == "left")
        return look_rig.towards_sun(azimuth, recipe["altitude"])

    def test_the_sun_comes_from_the_asked_side_of_the_picture(self):
        lo, hi = BOXES["car"]
        for view in (-160.0, -25.0, 0.0, 25.0, 100.0, 200.0):
            camera = look_rig.place_camera(lo, hi, "medium", view)
            for name in self.SUNS:
                self.assertLess(look_rig.screen_side(camera, self.sun(camera, name, "left")),
                                -0.25, (view, name))
                self.assertGreater(look_rig.screen_side(camera, self.sun(camera, name, "right")),
                                   0.25, (view, name))

    def test_left_and_right_are_the_camera_s_own(self):
        # A camera at +Z looking down -Z has +X on its right.
        camera = look_rig.place_camera(*BOXES["car"], "medium", 0.0)
        self.assertGreater(look_rig.screen_side(camera, (1.0, 0.0, 0.0)), 0.99)
        self.assertLess(look_rig.screen_side(camera, (-1.0, 0.0, 0.0)), -0.99)
        self.assertAlmostEqual(look_rig.screen_side(camera, (0.0, 1.0, 0.0)), 0.0, places=6)

    def test_a_key_from_either_side_lights_what_the_camera_sees(self):
        # No side of a subject is taken for its front, so the key does not
        # go by one: from the camera's left or right, it comes from the
        # camera's half of the sky and lights what faces the camera.
        for view in (25.0, -25.0, 45.0, 65.0, 115.0, 205.0, -70.0):
            camera = look_rig.place_camera(*BOXES["car"], "medium", view)
            back = tuple(-value for value in camera["forward"])
            flat = math.hypot(back[0], back[2])
            for name in ("midday", "afternoon", "golden_hour"):
                for side in ("left", "right"):
                    towards = self.sun(camera, name, side)
                    across = math.hypot(towards[0], towards[2])
                    self.assertGreater((towards[0] * back[0] + towards[2] * back[2])
                                       / (flat * across), 0.3, (view, name, side))
        self.assertFalse(hasattr(look_rig, "key_side"))

    def test_studio_key_fill_and_rim_keep_their_sides(self):
        camera = look_rig.place_camera(*BOXES["car"], "product", 25.0)
        for side, sign in (("left", -1.0), ("right", 1.0)):
            lights = {light["name"]: light for light in look_rig.studio_lights(camera, side)}
            across = {name: look_rig.screen_side(camera, light["towards"]) * sign
                      for name, light in lights.items()}
            self.assertGreater(across["key"], 0.4, side)
            self.assertLess(across["fill"], -0.4, side)
            self.assertLess(across["rim"], -0.2, side)      # behind, on the fill's side
            self.assertGreater(look_rig._dot(lights["rim"]["towards"], camera["forward"]), 0.5)
            self.assertLessEqual(lights["fill"]["stops"], -1.5)
            self.assertGreater(lights["rim"]["stops"], lights["key"]["stops"])
        plain = look_rig.studio_lights(camera)
        self.assertEqual([light["position"] for light in plain],
                         [light["position"] for light in look_rig.studio_lights(camera, "left")])

    def test_the_hours_keep_their_sun(self):
        self.assertEqual({name: (look_rig.LIGHTING[name]["altitude"], look_rig.LIGHTING[name]["angle"])
                          for name in self.SUNS},
                         {"midday": (65.0, 45.0), "afternoon": (28.0, 55.0),
                          "golden_hour": (6.0, 70.0), "night": (30.0, 110.0)})
        self.assertEqual([name for name, recipe in look_rig.LIGHTING.items() if recipe["haze"]],
                         ["golden_hour"])


class WhatWasFound(unittest.TestCase):
    """The second judge's cases."""

    def test_a_dome_around_everything_is_a_backdrop_not_the_subject(self):
        boxes = {"dome": ((-4000.0, -4000.0, -4000.0), (4000.0, 4000.0, 4000.0)),
                 "land": ((-500.0, 0.0, -500.0), (500.0, 200.0, 500.0)),
                 "person": ((60.0, 120.0, 40.0), (60.5, 121.8, 40.3))}
        self.assertEqual(look_rig.guess_subject(boxes), ["person"])
        # A shed round a car is part of the picture: it is not five times the car.
        boxes = {"shed": ((-3.0, 0.0, -4.0), (3.0, 3.0, 4.0)), "car": BOXES["car"]}
        self.assertEqual(look_rig.guess_subject(boxes), ["car", "shed"])
        self.assertEqual(look_rig.guess_subject({"dome": boxes["shed"]}), ["dome"])

    def test_what_lies_flat_is_left_out_of_a_guessed_subject_and_nothing_is_called_land(self):
        self.assertTrue(look_rig.lies_flat((1000.0, 200.0, 1000.0)))        # a fifth as high as wide
        self.assertFalse(look_rig.is_flat((1000.0, 200.0, 1000.0)))
        self.assertTrue(look_rig.lies_flat((5.0, 0.02, 5.0)))               # a rug
        # Whether a named subject is land to stand on is for the caller to say.
        self.assertFalse(hasattr(look_rig, "is_terrain"))

    def test_most_of_the_subject_has_to_rest_on_something(self):
        on = look_rig.stands_on
        self.assertEqual(on([0.0, 0.0, 0.0, None, None], 2.0), "ground")
        self.assertEqual(on([0.0, 0.0, None, None, None], 30.0), "nothing")        # a prop under a corner
        self.assertEqual(on([0.0, 0.0, 7.0, None, None], 30.0), "air")             # and a deck far under
        self.assertEqual(on([0.09] * 5, 2.0), "ground")                            # a gap of a twentieth
        self.assertEqual(on([0.11] * 5, 2.0), "air")
        self.assertEqual(on([0.015] * 5, 0.1), "ground")                           # 2 cm under a cup
        self.assertEqual(on([-2.4] * 5, 4.0), "ground")                            # a boulder half buried

    def test_a_portrait_of_someone_with_arms_out_is_still_head_and_shoulders(self):
        t_pose = ((-0.9, 0.0, -0.15), (0.9, 1.8, 0.15))
        lo, hi, what = look_rig.framed_box(*t_pose, "portrait")
        self.assertIn("head and shoulders", what)
        self.assertAlmostEqual(hi[0] - lo[0], 2 * 0.17 * 1.8, places=6)            # shoulders
        self.assertAlmostEqual(lo[1], 1.8 * (1.0 - look_rig.HEAD_AND_SHOULDERS), places=6)
        self.assertEqual((lo[2], hi[2]), (-0.15, 0.15))
        arms = look_rig.place_camera(*t_pose, "portrait")
        down = look_rig.place_camera(*PERSON, "portrait")
        self.assertLess(abs(arms["distance"] - down["distance"]), 0.35 * down["distance"])
        # A sofa is not a figure: all of it is framed.
        self.assertEqual(look_rig.framed_box((-1.0, 0.0, -0.4), (1.0, 0.9, 0.4), "portrait")[2],
                         "the whole subject")

    def test_a_subject_sunk_in_the_ground_is_seen_from_above_the_ground(self):
        lo, hi = (-2.0, -2.4, -2.0), (2.0, 1.6, 2.0)
        camera = look_rig.place_camera(lo, hi, "medium", ground_at=lambda x, z: 0.0, base_y=0.0)
        self.assertTrue(0.2 <= camera["position"][1] <= look_rig.STANDING, camera["position"])
        self.assertAlmostEqual(camera["height_above_ground"], camera["position"][1], places=6)

    def test_whoever_holds_the_camera_stands_on_the_ground_under_it(self):
        # A statue six metres tall seen from three metres down the slope: the
        # camera is at a person's height above its own ground, not the statue's.
        lo, hi = (-1.0, 0.0, -1.0), (1.0, 6.0, 1.0)
        camera = look_rig.place_camera(lo, hi, "medium", ground_at=lambda x, z: -3.0)
        self.assertTrue(0.2 <= camera["height_above_ground"] <= look_rig.STANDING)
        self.assertAlmostEqual(camera["position"][1], -3.0 + camera["height_above_ground"], places=6)

    def test_the_reply_s_sharp_range_is_the_lens_s(self):
        for name in ("car", "cup", "tower"):
            for shot in ("medium", "portrait", "product"):
                camera = look_rig.place_camera(*BOXES[name], shot)
                near, far = look_rig.depth_of_field(camera["focal"], camera["fstop"], camera["focus"])
                self.assertAlmostEqual(camera["sharp_from"], near, places=9)
                self.assertEqual(camera["sharp_to"], far)
                self.assertEqual(camera["rotate"][2], 0.0)                         # a level horizon
                self.assertTrue(0.0 < camera["near"] < camera["distance"])

    def test_sight_points_reach_half_way_to_every_corner(self):
        lo, hi = BOXES["car"]
        points = look_rig.sight_points(lo, hi)
        for i in range(3):
            spread = max(p[i] for p in points) - min(p[i] for p in points)
            self.assertAlmostEqual(spread, (hi[i] - lo[i]) / 2.0, places=9)
        self.assertEqual(len(set(points)), 9)


class ThirdLook(unittest.TestCase):
    """The third judge's cases."""

    FULL = [50.0] * 25                      # a top surface everywhere, at one height

    def test_guessing_among_thousands_is_quick_and_the_same(self):
        import time
        boxes = {"dome": ((-15000.0, -15000.0, -15000.0), (15000.0, 15000.0, 15000.0)),
                 "ground": ((-2000.0, -0.2, -2000.0), (2000.0, 0.0, 2000.0))}
        for i in range(4000):
            x, z = (i % 64) * 20.0 - 640.0, (i // 64) * 20.0 - 640.0
            boxes["crate_%04d" % i] = ((x, 0.0, z), (x + 2.0, 2.0, z + 2.0))
        started = time.perf_counter()
        guessed = look_rig.guess_subject(boxes)
        self.assertLess(time.perf_counter() - started, 1.0)
        self.assertEqual(len(guessed), 4000)
        self.assertNotIn("dome", guessed)
        self.assertNotIn("ground", guessed)
        # Two things as big as each other: neither is the other's backdrop.
        twins = {"a": ((-1.0, 0.0, -1.0), (1.0, 2.0, 1.0)), "b": ((-1.0, 0.0, -1.0), (1.0, 2.0, 1.0))}
        self.assertEqual(look_rig.guess_subject(twins), ["a", "b"])

    def test_a_camera_on_the_land_stands_near_its_edge_and_looks_across_it(self):
        lo, hi = (-500.0, 0.0, -300.0), (500.0, 200.0, 300.0)

        def ground(x, z):
            return 100.0 + 0.1 * x if abs(x) <= 500.0 and abs(z) <= 300.0 else None

        for view in (0.0, 25.0, 90.0, 200.0, -90.0):
            camera = look_rig.place_camera(lo, hi, "establishing", view, ground_at=ground,
                                           within=True)
            x, y, z = camera["position"]
            self.assertTrue(abs(x) < 500.0 and abs(z) < 300.0, (view, x, z))
            self.assertAlmostEqual(y, ground(x, z) + 1.6, places=6)
            self.assertAlmostEqual(camera["height_above_ground"], 1.6, places=6)
            self.assertEqual(camera["target"], (0.0, 100.0, 0.0))      # the land in the middle
            self.assertGreater(camera["distance"], 200.0)
            self.assertTrue(camera["cut"])
            self.assertIn("from a point on it", camera["framing"])
            self.assertEqual(camera["near"], 0.5)
            self.assertGreater(camera["far"], 1000.0)
            self.assertEqual((camera["focal"], camera["fstop"]), (20.0, 8.0))
            self.assertTrue(math.isinf(camera["sharp_to"]))
            # On the side asked for.
            self.assertGreater(x * math.sin(math.radians(view)) + z * math.cos(math.radians(view)), 0.0)
        # Land with a hole where the camera would stand: it steps in to where there is ground.
        camera = look_rig.place_camera(lo, hi, "establishing", 0.0, within=True,
                                       ground_at=lambda x, z: 100.0 if abs(z) < 150.0 else None)
        self.assertLess(abs(camera["position"][2]), 150.0)
        self.assertIsNotNone(camera["height_above_ground"])

    def test_the_subject_rule_keeps_the_camera_over_its_own_ground(self):
        # From up the slope the ground under the camera is above the height
        # the subject alone would give: the camera is still above that ground.
        lo, hi = BOXES["car"]
        camera = look_rig.place_camera(lo, hi, "medium", ground_at=lambda x, z: 5.0)
        self.assertGreaterEqual(camera["height_above_ground"], 0.2 - 1e-9)
        self.assertAlmostEqual(camera["position"][1], 5.2, places=6)

    def test_a_sunk_subject_is_seen_from_its_level_without_any_ground_given(self):
        lo, hi = (-2.0, -2.4, -2.0), (2.0, 1.6, 2.0)
        camera = look_rig.place_camera(lo, hi, "medium", base_y=0.0)
        self.assertAlmostEqual(camera["position"][1], 0.6 * 1.6, places=6)
        tower = look_rig.place_camera((-4.0, -5.0, -4.0), (4.0, 25.0, 4.0), "huge", base_y=0.0)
        self.assertAlmostEqual(tower["position"][1], 1.4, places=6)
        self.assertAlmostEqual(tower["height_above_ground"], 1.4, places=6)

    def test_the_near_plane_is_a_fifth_of_the_way_to_the_subject(self):
        lo, hi = BOXES["off_origin"]
        camera = look_rig.place_camera(lo, hi, "product", ground_at=lambda x, z: None)
        nearest = look_rig.frame_extent(camera["position"], camera["target"], lo, hi,
                                        camera["focal"])[1]
        self.assertAlmostEqual(camera["near"], 0.2 * nearest, places=6)

    def test_only_a_standing_figure_gets_head_and_shoulders(self):
        whole = "the whole subject"
        self.assertEqual(look_rig.framed_box((-0.5, 0.0, -0.5), (0.5, 1.5, 0.5), "portrait")[2], whole)
        self.assertEqual(look_rig.framed_box((-0.15, 0.0, -0.15), (0.15, 1.0, 0.15), "portrait")[2], whole)
        self.assertNotEqual(look_rig.framed_box((-0.3, 0.0, -0.3), (0.3, 1.3, 0.3), "portrait")[2], whole)
        self.assertEqual(look_rig.framed_box(*PERSON, "medium")[2], whole)

    def test_sharpness_reaches_infinity_only_past_the_hyperfocal_distance(self):
        near, far = look_rig.depth_of_field(20.0, 8.0, 100.0)
        self.assertTrue(math.isinf(far) and 1.5 < near < 1.8)
        near, far = look_rig.depth_of_field(85.0, 2.2, 3.0)
        self.assertTrue(2.9 < near < 3.0 < far < 3.1, (near, far))
        hyperfocal = 0.05 * 0.05 / (4.0 * 0.00003) + 0.05
        self.assertTrue(math.isinf(look_rig.depth_of_field(50.0, 4.0, hyperfocal + 0.01)[1]))
        self.assertFalse(math.isinf(look_rig.depth_of_field(50.0, 4.0, hyperfocal - 0.5)[1]))



class FourthLook(unittest.TestCase):
    """The fourth judge's cases."""

    def test_the_camera_stands_as_far_out_on_the_land_as_asked(self):
        lo, hi = (-500.0, 0.0, -500.0), (500.0, 60.0, 500.0)
        near = look_rig.place_camera(lo, hi, "establishing", 0.0, within=0.4)
        far = look_rig.place_camera(lo, hi, "establishing", 0.0, within=0.8)
        same = look_rig.place_camera(lo, hi, "establishing", 0.0, within=True)
        self.assertAlmostEqual(near["position"][2], 200.0, places=6)
        self.assertAlmostEqual(far["position"][2], 400.0, places=6)
        self.assertEqual(far["position"], same["position"])
        outside = look_rig.place_camera(lo, hi, "establishing", 0.0)
        self.assertGreater(outside["position"][2], 500.0)
        self.assertFalse(outside["cut"])

    def test_frames_are_measured_in_an_order_that_is_spread_wherever_it_stops(self):
        frames = [1 + 20 * i for i in range(13)]            # 1 to 241
        order = look_rig.spread(frames, 1)
        self.assertEqual(sorted(order), frames[1:])         # the current frame is known
        self.assertEqual(order[:4], [241, 121, 61, 181])    # the far end, then halves
        # Wherever the measuring stops, no stretch of the range is left
        # unlooked at that is much wider than an even spread would leave.
        for taken in range(1, len(order) + 1):
            have = sorted([1] + order[:taken])
            widest = max(b - a for a, b in zip(have, have[1:]))
            self.assertLessEqual(widest, 3 * 240.0 / taken, taken)
        # From the middle, the far end is the one farther off; from the end, the start.
        self.assertEqual(look_rig.spread(frames, 101)[0], 241)
        self.assertEqual(look_rig.spread(frames, 241)[0], 1)
        # A current frame that is not one of them: all are measured.
        self.assertEqual(sorted(look_rig.spread(frames, 7)), frames)
        self.assertEqual(look_rig.spread([], 1), [])
        self.assertEqual(look_rig.spread([5], 5), [])

    def test_sky_rays_cover_the_whole_sky_from_the_horizon_up(self):
        rays = look_rig.sky_rays()
        self.assertAlmostEqual(sum(share for _, share in rays), 1.0, places=9)
        for towards, share in rays:
            self.assertAlmostEqual(math.hypot(*towards), 1.0, places=9)
            self.assertGreater(towards[1], 0.0)
            self.assertGreater(share, 0.0)
        lifts = sorted({round(math.degrees(math.asin(towards[1])), 2) for towards, _ in rays})
        self.assertLess(lifts[0], 5.0)                       # light comes in from the side too
        self.assertEqual(lifts[-1], 90.0)
        # Under a flat roof with open sides, only the low rays see the sky:
        # a tenth of it or so, not none.
        low = sum(share for towards, share in rays if towards[1] < math.sin(math.radians(6.5)))
        self.assertTrue(0.08 <= low <= 0.15, low)
        # All round the compass at every height, not along one line.
        for lift in lifts[:-1]:
            ring = [towards for towards, _ in rays
                    if abs(math.degrees(math.asin(towards[1])) - lift) < 0.01]
            self.assertGreaterEqual(len(ring), 16)
            self.assertAlmostEqual(sum(t[0] for t in ring), 0.0, places=6)
            self.assertAlmostEqual(sum(t[2] for t in ring), 0.0, places=6)


def turned(points, degrees, move=(0.0, 0.0)):
    """Points (x, z) turned about the up axis, +Z towards +X, and moved."""
    c, t = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return [(x * c + z * t + move[0], z * c - x * t + move[1]) for x, z in points]


def ngon(sides, radius=1.0):
    return [(radius * math.sin(2.0 * math.pi * i / sides), radius * math.cos(2.0 * math.pi * i / sides))
            for i in range(sides)]


class Shape(unittest.TestCase):
    """A subject as a shot needs it: nothing of it hangs on which way it
    faces, where it is, or how many sides it has."""

    CHAIR = [(-0.7, -0.4), (0.7, -0.4), (0.7, 0.4), (-0.7, 0.4), (0.1, 0.2)]
    SOFA = [(-1.2, -0.45), (1.2, -0.45), (1.2, 2.05), (0.3, 2.05), (0.3, 0.45), (-1.2, 0.45)]
    TURNS = (0.0, 5.0, 10.0, 20.0, 33.3, 45.0, 61.0, 89.0, 90.0, 123.0, 160.0, 271.5)
    SHAPES = {"chair": CHAIR, "sofa": SOFA, "triangle": ngon(3), "pentagon": ngon(5),
              "hexagon": ngon(6), "drum": ngon(12), "barrel": ngon(24), "table": ngon(32, 0.8),
              "wall": [(-4.0, -0.1), (4.0, -0.1), (4.0, 0.1), (-4.0, 0.1)]}

    def test_a_rectangle_is_as_long_and_wide_as_it_is_and_a_disc_its_diameter(self):
        chair = look_rig.shape(self.CHAIR, 0.0, 0.9)
        self.assertEqual(len(chair["outline"]), 4)                  # the point inside is no corner
        self.assertAlmostEqual(chair["length"], 1.4, places=9)
        self.assertAlmostEqual(chair["width"], 0.8, places=9)
        self.assertAlmostEqual(chair["radius"], math.hypot(0.7, 0.4), places=9)
        self.assertAlmostEqual(math.hypot(*chair["centre"]), 0.0, places=9)
        self.assertEqual((chair["low"], chair["high"]), (0.0, 0.9))
        disc = look_rig.shape(ngon(360, 3.0), 0.0, 1.0)
        self.assertAlmostEqual(disc["length"], 6.0, delta=0.001)
        self.assertAlmostEqual(disc["width"], 6.0, delta=0.001)
        self.assertAlmostEqual(disc["radius"], 3.0, places=6)
        # Three sides: as wide as it is high, as long as a side.
        side = math.sqrt(3.0)
        three = look_rig.shape(ngon(3), 0.0, 1.0)
        self.assertAlmostEqual(three["width"], 1.5, places=9)
        self.assertAlmostEqual(three["length"], side, places=9)
        self.assertAlmostEqual(three["radius"], 1.0, places=9)
        # A line is as long as it is, and a point is a point.
        line = look_rig.shape([(0.0, 0.0), (3.0, 4.0), (1.5, 2.0)], 0.0, 1.0)
        self.assertAlmostEqual(line["length"], 5.0, places=9)
        self.assertAlmostEqual(line["width"], 0.0, places=9)
        self.assertAlmostEqual(line["radius"], 2.5, places=9)
        point = look_rig.shape([(2.0, 5.0)], 0.0, 1.0)
        self.assertEqual((point["length"], point["width"], point["radius"], point["centre"]),
                         (0.0, 0.0, 0.0, (2.0, 5.0)))
        # An obtuse triangle: the circle round it has its longest side for a diameter.
        blunt = look_rig.shape([(-2.0, 0.0), (2.0, 0.0), (0.0, 0.5)], 0.0, 1.0)
        self.assertAlmostEqual(blunt["radius"], 2.0, places=9)
        self.assertAlmostEqual(math.hypot(*blunt["centre"]), 0.0, places=9)

    def test_girth_walks_the_outline_once_and_measures_what_looking_at_every_corner_does(self):
        def slow(ring):
            width, area, lying = float("inf"), float("inf"), 0.0
            for i, a in enumerate(ring):
                b = ring[(i + 1) % len(ring)]
                length = math.hypot(b[0] - a[0], b[1] - a[1])
                ux, uz = (b[0] - a[0]) / length, (b[1] - a[1]) / length
                along = [x * ux + z * uz for x, z in ring]
                across = [z * ux - x * uz for x, z in ring]
                long_, wide = max(along) - min(along), max(across) - min(across)
                if wide < width:
                    width, lying = wide, long_
                area = min(area, long_ * wide)
            return area / width, width

        import random
        dice = random.Random(7)
        for trial in range(300):
            count = dice.choice((3, 4, 5, 8, 30, 200))
            stretch, lean = dice.uniform(0.05, 1.0), dice.uniform(0.0, 180.0)
            points = turned([(dice.gauss(0.0, 1.0), dice.gauss(0.0, 1.0) * stretch)
                             for _ in range(count)], lean, (dice.uniform(-50, 50), dice.uniform(-50, 50)))
            ring = look_rig.outline(points)
            if len(ring) < 3:
                continue
            for way in (ring, ring[::-1], ring[2:] + ring[:2]):     # either way round, from any corner
                got, wanted = look_rig.girth(way), slow(ring)
                self.assertAlmostEqual(got[0], wanted[0], delta=1e-9, msg=(trial, count))
                self.assertAlmostEqual(got[1], wanted[1], delta=1e-9, msg=(trial, count))
        # A rectangle of many points along its sides, and a round thing of
        # thousands: measured in the time of a walk round them.
        import time
        started = time.monotonic()
        disc = look_rig.shape(ngon(20000, 5.0), 0.0, 1.0)
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertAlmostEqual(disc["length"], 10.0, delta=1e-5)
        self.assertAlmostEqual(disc["width"], 10.0, delta=1e-5)
        self.assertAlmostEqual(disc["radius"], 5.0, delta=1e-9)

    def test_a_shape_turned_and_moved_measures_the_same(self):
        for name, points in self.SHAPES.items():
            first = look_rig.shape(points, 0.0, 1.0)
            for degrees in self.TURNS:
                for move in ((0.0, 0.0), (137.3, -48.6), (-2000.0, 1500.0)):
                    found = look_rig.shape(turned(points, degrees, move), 0.0, 1.0)
                    said = (name, degrees, move)
                    for key in ("length", "width", "radius"):
                        self.assertAlmostEqual(found[key], first[key], delta=1e-8, msg=said + (key,))
                    back = turned([(found["centre"][0] - move[0], found["centre"][1] - move[1])],
                                  -degrees)[0]
                    self.assertAlmostEqual(math.dist(back, first["centre"]), 0.0, delta=1e-8, msg=said)
                    # How far it reaches towards a side turns with it.
                    for side in (0.0, 25.0, 70.0, 180.0, 250.0):
                        self.assertAlmostEqual(look_rig.reach(found, side + degrees),
                                               look_rig.reach(first, side), delta=1e-8, msg=said)

    def test_the_reach_of_a_shape_is_to_its_outline(self):
        chair = look_rig.shape(self.CHAIR, 0.0, 0.9)
        self.assertAlmostEqual(look_rig.reach(chair, 0.0), 0.4, places=9)       # towards +Z
        self.assertAlmostEqual(look_rig.reach(chair, 90.0), 0.7, places=9)      # towards +X
        self.assertAlmostEqual(look_rig.reach(chair, 180.0), 0.4, places=9)
        self.assertAlmostEqual(look_rig.reach(chair, math.degrees(math.atan2(0.7, 0.4))),
                               math.hypot(0.7, 0.4), places=9)                  # to a corner
        x, z = look_rig.spot(chair, 90.0, 0.5)
        self.assertAlmostEqual(x, 0.35, places=9)
        self.assertAlmostEqual(z, 0.0, places=9)
        x, z = look_rig.spot(chair, 0.0, 1.0, 0.5)
        self.assertAlmostEqual(z, 0.9, places=9)
        # The points a camera should see lie inside it, whichever the view.
        for view in (0.0, 25.0, 45.0, 200.0):
            points = look_rig.sight_points_in(chair, view)
            self.assertEqual(len(points), 9)
            self.assertEqual(points[0], (0.0, 0.45, 0.0))
            for x, y, z in points:
                self.assertTrue(abs(x) <= 0.7 and abs(z) <= 0.4 and 0.0 < y < 0.9, (view, x, y, z))
            self.assertEqual(sorted({round(y, 9) for _, y, _ in points}), [0.225, 0.45, 0.675])

    def test_the_shot_of_a_shape_is_the_same_however_it_and_the_view_are_turned(self):
        for name, points in self.SHAPES.items():
            for shot in ("product", "medium", "portrait", "environment"):
                for view in (25.0, 45.0, -60.0):
                    first = look_rig.place_camera(None, None, shot, view,
                                                  shape=look_rig.shape(points, 0.0, 1.9))
                    for degrees in self.TURNS[1:]:
                        move = (41.5, -7.25)
                        found = look_rig.place_camera(
                            None, None, shot, view + degrees,
                            shape=look_rig.shape(turned(points, degrees, move), 0.0, 1.9))
                        said = (name, shot, view, degrees)
                        for key in ("focal", "fstop", "framing", "cut"):
                            self.assertEqual(found[key], first[key], said + (key,))
                        for key in ("distance", "fills", "focus", "radius", "near", "far"):
                            self.assertAlmostEqual(found[key], first[key],
                                                   delta=1e-6 * max(1.0, first[key]), msg=said + (key,))
                        for key in ("position", "target"):
                            x, y, z = found[key]
                            back = turned([(x - move[0], z - move[1])], -degrees)[0]
                            self.assertAlmostEqual(math.dist((back[0], y, back[1]), first[key]), 0.0,
                                                   delta=1e-6 * max(1.0, first["distance"]),
                                                   msg=said + (key,))

    def test_a_shape_is_held_as_tightly_as_its_outline_allows(self):
        # A box as a shape is the box: the same shot as from its corners.
        lo, hi = BOXES["car"]
        car = look_rig.shape([(lo[0], lo[2]), (hi[0], lo[2]), (hi[0], hi[2]), (lo[0], hi[2])],
                             lo[1], hi[1])
        for view in (0.0, 25.0, 90.0, 200.0):
            boxed = look_rig.place_camera(lo, hi, "medium", view)
            shaped = look_rig.place_camera(None, None, "medium", view, shape=car)
            for key in ("distance", "fills", "radius", "focus"):
                self.assertAlmostEqual(shaped[key], boxed[key], places=6, msg=(view, key))
            self.assertAlmostEqual(math.dist(shaped["position"], boxed["position"]), 0.0, places=6)
        # A barrel is held nearer than the box round it would be: its
        # outline has no corners out there.
        barrel = look_rig.shape(ngon(24, 0.3), 0.0, 0.9)
        round_ = look_rig.place_camera(None, None, "product", 25.0, shape=barrel)
        square = look_rig.place_camera((-0.3, 0.0, -0.3), (0.3, 0.9, 0.3), "product", 25.0)
        self.assertLess(round_["distance"], square["distance"])
        self.assertAlmostEqual(round_["fills"], look_rig.SHOTS["product"]["fill"], delta=1e-6)
        # The camera stands outside the circle round the shape.
        self.assertGreater(math.hypot(round_["position"][0], round_["position"][2]), 0.3)
        # The scene as a ball: the far plane holds all of it.
        far = look_rig.place_camera(None, None, "product", 25.0, shape=barrel,
                                    scene={"centre": (0.0, 0.45, 0.0), "radius": 900.0})
        self.assertGreater(far["far"], far["distance"] + 900.0)

    def test_a_portrait_of_a_shape_is_its_head_and_shoulders_from_any_side(self):
        figure = look_rig.shape([(-0.9, -0.15), (0.9, -0.15), (0.9, 0.15), (-0.9, 0.15)], 0.0, 1.8)
        part, what = look_rig.framed_shape(figure, "portrait", 25.0)
        self.assertIn("head and shoulders", what)
        self.assertAlmostEqual(part["radius"], 0.17 * 1.8, places=9)               # shoulders
        self.assertAlmostEqual(part["low"], 1.8 * (1.0 - look_rig.HEAD_AND_SHOULDERS), places=9)
        self.assertEqual(part["centre"], figure["centre"])
        for x, z in part["outline"]:
            self.assertAlmostEqual(math.hypot(x, z), 0.17 * 1.8, places=9)
        distances = [look_rig.place_camera(None, None, "portrait", view, shape=figure)["distance"]
                     for view in (0.0, 25.0, 45.0, 90.0, 200.0)]
        self.assertLess(max(distances) - min(distances), 1e-6)
        # A sofa is not a figure: all of it is framed.
        sofa = look_rig.shape(self.SOFA, 0.0, 0.9)
        self.assertEqual(look_rig.framed_shape(sofa, "portrait")[1], "the whole subject")
        self.assertIs(look_rig.framed_shape(sofa, "portrait")[0], sofa)

    def test_land_is_stood_on_as_far_out_as_its_outline_goes(self):
        land = look_rig.shape(turned([(-500.0, -300.0), (500.0, -300.0), (500.0, 300.0),
                                      (-500.0, 300.0)], 30.0), 0.0, 40.0)
        for view, edge in ((30.0, 300.0), (120.0, 500.0), (210.0, 300.0)):
            camera = look_rig.place_camera(None, None, "establishing", view, shape=land,
                                           ground_at=lambda x, z: 12.0, within=0.8)
            self.assertAlmostEqual(math.hypot(camera["position"][0], camera["position"][2]),
                                   0.8 * edge, delta=1e-6, msg=view)
            self.assertAlmostEqual(camera["position"][1], 12.0 + 1.6, places=6)
            self.assertIn("from a point on it", camera["framing"])

    def test_a_ground_a_hair_off_level_moves_the_camera_a_hair(self):
        # Where the real ground lifts the camera so the subject no longer
        # fits, it steps back; a ground a thousandth of a millimetre higher
        # must not step it back a tenth of the way.
        lo, hi = (-30.0, 0.0, -30.0), (30.0, 8.0, 30.0)
        level = look_rig.place_camera(lo, hi, "environment", 25.0, ground_at=lambda x, z: 0.0)
        for lift in (1e-9, 1e-6, -1e-6, 1e-3):
            lifted = look_rig.place_camera(lo, hi, "environment", 25.0, ground_at=lambda x, z: lift)
            self.assertAlmostEqual(lifted["distance"], level["distance"], delta=0.01, msg=lift)
            self.assertLessEqual(lifted["fills"], look_rig.SHOTS["environment"]["fill"] + 1e-6)
        # A ground a metre up does move it, and the subject still fits.
        up = look_rig.place_camera(lo, hi, "environment", 25.0, ground_at=lambda x, z: 1.0)
        self.assertLessEqual(up["fills"], look_rig.SHOTS["environment"]["fill"] + 1e-6)

    def test_sky_rays_turn_with_the_view(self):
        plain, some = look_rig.sky_rays(), look_rig.sky_rays(start=37.0)
        self.assertEqual(len(plain), len(some))
        self.assertAlmostEqual(sum(weight for _, weight in some), 1.0, places=9)
        for (a, weight_a), (b, weight_b) in zip(plain, some):
            self.assertEqual(weight_a, weight_b)
            self.assertAlmostEqual(a[1], b[1], places=12)
            x, z = turned([(a[0], a[2])], 37.0)[0]
            self.assertAlmostEqual(math.dist((x, z), (b[0], b[2])), 0.0, places=9)


def travel(azimuth: float, altitude: float):
    """The way a sun's light travels: the reverse of towards_sun."""
    return tuple(-v for v in look_rig.towards_sun(azimuth, altitude))


class MeasuredShot(unittest.TestCase):
    """check_shot's numbers, on known vectors."""

    FORWARD = (0.0, 0.0, -1.0)          # a camera at (0, 1.6, 8) looking down -Z

    def off_axis(self, forward, travelling, up=(0.0, 1.0, 0.0)):
        return look_rig.light_off_axis(forward, tuple(-v for v in travelling), up)

    def test_light_travelling_along_the_camera_s_forward_is_0_and_against_it_180(self):
        along = self.off_axis(self.FORWARD, (0.0, 0.0, -1.0))
        against = self.off_axis(self.FORWARD, (0.0, 0.0, 1.0))
        self.assertAlmostEqual(along["angle_from_camera_deg"], 0.0, places=6)
        self.assertAlmostEqual(against["angle_from_camera_deg"], 180.0, places=6)
        self.assertEqual((along["side_of_picture"], against["side_of_picture"]),
                         ("centre", "centre"))

    def test_the_side_is_the_side_of_the_picture_the_light_comes_from(self):
        # Travelling towards +X means coming from -X: the camera's left here.
        left = self.off_axis(self.FORWARD, (1.0, 0.0, 0.0))
        right = self.off_axis(self.FORWARD, (-1.0, 0.0, 0.0))
        self.assertAlmostEqual(left["angle_from_camera_deg"], 90.0, places=6)
        self.assertEqual((left["side_of_picture"], right["side_of_picture"]), ("left", "right"))
        # Turn the camera round: the same light is on the other side.
        behind = self.off_axis((0.0, 0.0, 1.0), (1.0, 0.0, 0.0))
        self.assertEqual(behind["side_of_picture"], "right")

    def test_the_angle_is_round_the_up_axis_and_the_elevation_is_above_the_horizon(self):
        sloping = self.off_axis(self.FORWARD, (0.0, -0.5, -1.0))     # down and along
        self.assertAlmostEqual(sloping["angle_from_camera_deg"], 0.0, places=6)
        self.assertAlmostEqual(sloping["elevation_deg"], math.degrees(math.atan(0.5)), places=6)
        # A camera looking up and a light below the horizon change neither.
        tilted = self.off_axis((0.0, 0.5, -1.0), (0.0, 0.5, 1.0))
        self.assertAlmostEqual(tilted["angle_from_camera_deg"], 180.0, places=6)
        self.assertLess(tilted["elevation_deg"], 0.0)

    def test_straight_overhead_has_no_direction_round_the_up_axis(self):
        sun = self.off_axis(self.FORWARD, (0.0, -1.0, 0.0))
        self.assertIsNone(sun["angle_from_camera_deg"])
        self.assertIsNone(sun["side_of_picture"])
        self.assertAlmostEqual(sun["elevation_deg"], 90.0, places=6)
        self.assertIsNone(self.off_axis((0.0, 1.0, 0.0), (0.0, 0.0, -1.0))["angle_from_camera_deg"])

    def test_a_z_up_scene_counts_round_its_own_up(self):
        forward, sun = (0.0, 1.0, 0.0), (0.0, 1.0, -0.5)      # looking along +Y, sun along it, down
        measured = look_rig.light_off_axis(forward, tuple(-v for v in sun), (0.0, 0.0, 1.0))
        self.assertAlmostEqual(measured["angle_from_camera_deg"], 0.0, places=6)
        self.assertGreater(measured["elevation_deg"], 0.0)

    def test_the_sky_azimuth_the_rig_sets_is_measured_back_as_the_angle_it_asked_for(self):
        # A camera at bearing 335 and the sun's azimuth for 45 degrees off it on its left:
        # the number the tool reports is the angle, whatever the azimuth is.
        for bearing in (0.0, 90.0, 200.0, 335.0):
            for angle in (20.0, 45.0, 135.0, 160.0):
                for mirrored in (False, True):
                    azimuth = look_rig.sun_azimuth(bearing, angle, mirrored)
                    forward = (math.sin(math.radians(bearing)), 0.0,
                               -math.cos(math.radians(bearing)))
                    measured = look_rig.light_off_axis(forward, look_rig.towards_sun(azimuth, 6.0))
                    self.assertAlmostEqual(measured["angle_from_camera_deg"], angle, places=6)
                    self.assertEqual(measured["side_of_picture"], "left" if mirrored else "right")
                    self.assertAlmostEqual(measured["elevation_deg"], 6.0, places=6)

    def test_the_eval_s_sky_numbers_are_the_angles_measured_off_each_camera(self):
        # Solar Azimuth 200 on a sky node, read as the sun prim it makes
        # (rotateY -20, rotateX -6): 20 degrees off a camera looking down -Z,
        # 45 off one at bearing 335.
        sun = (math.sin(math.radians(20.0)) * math.cos(math.radians(6.0)),
               -math.sin(math.radians(6.0)),
               -math.cos(math.radians(20.0)) * math.cos(math.radians(6.0)))
        plain = self.off_axis(self.FORWARD, sun)
        turned = self.off_axis((math.sin(math.radians(335.0)), 0.0,
                                -math.cos(math.radians(335.0))), sun)
        self.assertAlmostEqual(plain["angle_from_camera_deg"], 20.0, places=6)
        self.assertAlmostEqual(turned["angle_from_camera_deg"], 45.0, places=6)
        self.assertAlmostEqual(plain["elevation_deg"], 6.0, places=6)

    def test_the_lens_in_full_frame_terms(self):
        self.assertAlmostEqual(look_rig.full_frame_focal(50.0, 36.0), 50.0)
        self.assertAlmostEqual(look_rig.full_frame_focal(50.0, 20.955), 85.9, places=1)
        self.assertAlmostEqual(look_rig.full_frame_focal(0.5, 0.20955), 85.9, places=1)
        self.assertAlmostEqual(look_rig.field_of_view(18.0, 36.0), 90.0, places=6)

    def test_stops_are_intensity_and_exposure_from_an_intensity_of_one(self):
        self.assertAlmostEqual(look_rig.light_stops(1.0), 0.0)
        self.assertAlmostEqual(look_rig.light_stops(4.0, 1.0), 3.0)
        self.assertAlmostEqual(look_rig.light_stops(0.5, 0.0), -1.0)
        self.assertIsNone(look_rig.light_stops(0.0))

    def test_the_frame_fill_follows_a_camera_as_it_stands(self):
        box = [(x, y, z) for x in (-1, 1) for y in (0, 2) for z in (-1, 1)]
        here = (0.0, 1.0, 8.0)
        right, up = (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)
        # The same as frame_extent for a level camera.
        level = look_rig.frame_fill(here, self.FORWARD, right, up, box, 40.0, 36.0)
        again = look_rig.frame_extent(here, (0.0, 1.0, 0.0), (-1, 0, -1), (1, 2, 1), 40.0)[0]
        self.assertAlmostEqual(level["extent"], again, places=9)
        self.assertFalse(level["behind"])
        self.assertAlmostEqual(level["near"], 7.0)
        # A wider subject spans more of the frame, and a long lens cuts it.
        self.assertLess(level["extent"], 1.0)
        self.assertGreater(look_rig.frame_fill(here, self.FORWARD, right, up, box, 400.0,
                                               36.0)["extent"], 1.0)
        # Its width and height as shares of the frame's: the near face, 7 m off,
        # is 2 m wide and 2 m tall.
        tan_w = 36.0 / 2.0 / 40.0
        self.assertAlmostEqual(level["width"], 1.0 / (7.0 * tan_w), places=6)
        self.assertAlmostEqual(level["height"], 1.0 / (7.0 * tan_w / look_rig.ASPECT), places=6)
        # A camera turned away has the subject behind it.
        away = look_rig.frame_fill(here, (0.0, 0.0, 1.0), (-1.0, 0.0, 0.0), up, box, 40.0, 36.0)
        self.assertTrue(away["behind"])
        self.assertTrue(math.isinf(away["extent"]))
        self.assertIsNone(away["width"])

    def test_a_rolled_camera_is_measured_where_it_stands(self):
        box = [(x, y, 0.0) for x in (-1, 1) for y in (-0.2, 0.2)]
        here = (0.0, 0.0, 8.0)
        flat = look_rig.frame_fill(here, self.FORWARD, (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), box,
                                   40.0, 36.0)
        turn = math.radians(90.0)
        right, up = (math.cos(turn), math.sin(turn), 0.0), (-math.sin(turn), math.cos(turn), 0.0)
        rolled = look_rig.frame_fill(here, self.FORWARD, right, up, box, 40.0, 36.0)
        # The wide box now runs up the frame: it is taller than it is wide.
        self.assertGreater(flat["width"], flat["height"])
        self.assertGreater(rolled["height"], rolled["width"])

    def test_the_depth_of_field_scales_with_the_sensor(self):
        full = look_rig.depth_of_field(50.0, 4.0, 5.0)
        same = look_rig.depth_of_field(50.0, 4.0, 5.0, look_rig.CONFUSION)
        small = look_rig.depth_of_field(50.0, 4.0, 5.0, look_rig.CONFUSION * 0.5)
        self.assertEqual(full, same)
        self.assertLess(small[1] - small[0], full[1] - full[0])


_views_spec = importlib.util.spec_from_file_location(
    "look_views", ROOT / "houdini" / "scripts" / "python" / "houdini_copilot_bridge" / "look_views.py")
look_views = importlib.util.module_from_spec(_views_spec)
_views_spec.loader.exec_module(look_views)


class ViewModes(unittest.TestCase):
    def test_a_name_a_group_and_an_angle_make_views(self):
        views = look_views.parse_views("front, 30:20, orthos")
        self.assertEqual([v["label"] for v in views],
                         ["front", "az 30 el 20", "front", "right", "top"])
        self.assertEqual((views[1]["azimuth"], views[1]["elevation"]), (30.0, 20.0))

    def test_no_view_is_one_three_quarter_view(self):
        (one,) = look_views.parse_views("")
        self.assertEqual((one["azimuth"], one["elevation"]), look_views.DIRECTIONS["three_quarter"])

    def test_a_turntable_goes_all_the_way_round(self):
        views = look_views.parse_views("turntable:4")
        self.assertEqual([v["azimuth"] for v in views], [0.0, 90.0, 180.0, 270.0])

    def test_the_scene_camera_is_a_view(self):
        (one,) = look_views.parse_views("camera")
        self.assertIsNone(one["azimuth"])

    def test_nonsense_is_refused_with_what_is_allowed(self):
        with self.assertRaises(ValueError) as error:
            look_views.parse_views("sideways")
        self.assertIn("front", str(error.exception))
        with self.assertRaises(ValueError) as error:
            look_views.parse_views("a:b")
        self.assertIn("azimuth:elevation", str(error.exception))
        with self.assertRaises(ValueError):
            look_views.parse_views("turntable:12,front")

    def test_shading_names_map_to_the_opengl_modes(self):
        for name, mode in (("wireframe", "wire"), ("xray", "smoothwire"), ("solid", "smooth"),
                           ("shaded", "smooth"), ("hidden-line", "hidden"), ("", "smooth")):
            self.assertEqual(look_views.parse_shading(name)[1], mode, name)
        with self.assertRaises(ValueError):
            look_views.parse_shading("glossy")

    def test_frames_are_listed_or_spread_across_a_range(self):
        self.assertEqual(look_views.parse_frames("1, 12,24"), [1.0, 12.0, 24.0])
        self.assertEqual(look_views.parse_frames("1-25", 5), [1.0, 7.0, 13.0, 19.0, 25.0])
        self.assertEqual(len(look_views.parse_frames("1-48")), look_views.DEFAULT_FRAMES)
        self.assertEqual(len(look_views.parse_frames("1-48:8")), 8)
        self.assertEqual(look_views.parse_frames("-10-10:3"), [-10.0, 0.0, 10.0])
        self.assertEqual(look_views.parse_frames(""), [])
        with self.assertRaises(ValueError):
            look_views.parse_frames(",".join(map(str, range(40))))

    def test_a_direction_is_where_the_camera_sits(self):
        for (az, el), want in (((0, 0), (0, 0, 1)), ((90, 0), (1, 0, 0)),
                               ((180, 0), (0, 0, -1)), ((0, 90), (0, 1, 0))):
            got = look_views.direction_of(az, el)
            for a, b in zip(got, want):
                self.assertAlmostEqual(a, b, places=6)

    def test_sheet_columns_fit_the_count(self):
        self.assertEqual([look_views.columns_for(n) for n in (1, 2, 3, 4, 6, 9, 12)],
                         [1, 2, 3, 2, 3, 3, 4])

    def test_the_sheet_holds_every_picture_under_its_label(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow is not here")
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            paths = []
            for index in range(5):
                path = f"{folder}/{index}.png"
                Image.new("RGB", (640, 360), (40 * index, 90, 90)).save(path)
                paths.append(path)
            width, height = look_views.compose(paths, list("abcde"), f"{folder}/sheet.png")
            self.assertEqual((width, height), (3 * 640, 2 * (360 + look_views.LABEL)))
            with Image.open(f"{folder}/sheet.png") as sheet:
                # The fourth picture is first in the second row, under its label.
                self.assertEqual(sheet.getpixel((10, 360 + 2 * look_views.LABEL + 10)), (120, 90, 90))


if __name__ == "__main__":
    unittest.main()
