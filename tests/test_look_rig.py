"""The numbers setup_look_rig builds from: lens by subject size, a camera
that holds the whole subject, a sun placed relative to that camera. No
Houdini needed.

    .venv/Scripts/python.exe -m unittest tests.test_look_rig -v
"""

from __future__ import annotations

import importlib.util
import math
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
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


class ShotBySize(unittest.TestCase):
    def test_the_shot_follows_the_subject_s_size(self):
        for size, shot in (((0.08, 0.1, 0.08), "macro"), ((0.4, 0.3, 0.4), "product"),
                           ((1.8, 1.4, 4.4), "medium"), ((8, 30, 8), "huge"),
                           ((40, 6, 60), "environment"), ((1800, 240, 1400), "establishing")):
            self.assertEqual(look_rig.pick_shot(size), shot, size)

    def test_every_shot_names_a_known_lighting(self):
        for name, spec in look_rig.SHOTS.items():
            self.assertIn(spec["lighting"], look_rig.LIGHTING, name)


class CameraPlacement(unittest.TestCase):
    def test_the_whole_subject_is_in_frame_for_every_shot_and_side(self):
        for name, (lo, hi) in BOXES.items():
            for shot, spec in look_rig.SHOTS.items():
                for side in (-140.0, 0.0, 25.0, 90.0):
                    camera = look_rig.place_camera(lo, hi, shot, side)
                    extent, near, _ = look_rig.frame_extent(
                        camera["position"], camera["target"], lo, hi, camera["focal"])
                    label = (name, shot, side)
                    self.assertLessEqual(extent, spec["fill"] + 1e-3, label)
                    # And as near as the shot allows. A standing person looking
                    # down at something far smaller cannot fill the frame.
                    rule, amount = spec["height"]
                    if rule != "eye" or hi[1] - lo[1] >= 2 * amount:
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
        lo, hi = (-0.25, 0.0, -0.15), (0.25, 1.8, 0.15)
        portrait = look_rig.place_camera(lo, hi, "portrait")
        self.assertEqual(portrait["fstop"], 2.2)
        # A long lens close to a deep subject at its usual stop would leave
        # the far end soft: it is stopped down until all of it is sharp.
        lo, hi = (-1.0, 0.0, -9.0), (1.0, 2.0, 9.0)
        truck = look_rig.place_camera(lo, hi, "medium", 0.0, focal=120.0)
        _, near, far = look_rig.frame_extent(truck["position"], truck["target"], lo, hi, 120.0)
        self.assertGreater(truck["fstop"], look_rig.SHOTS["medium"]["fstop"])
        self.assertLessEqual(truck["sharp_from"], near)
        self.assertGreaterEqual(truck["sharp_to"], far)

    def test_the_camera_stands_on_the_ground_it_is_given(self):
        lo, hi = BOXES["valley"]
        camera = look_rig.place_camera(lo, hi, "establishing", ground_y=180.0)
        self.assertAlmostEqual(camera["position"][1], 181.6, places=6)
        self.assertAlmostEqual(camera["height_above_ground"], 1.6, places=6)

    def test_an_asked_for_lens_and_stop_are_kept(self):
        lo, hi = BOXES["car"]
        camera = look_rig.place_camera(lo, hi, "medium", focal=65.0, fstop=2.8)
        self.assertEqual((camera["focal"], camera["fstop"]), (65.0, 2.8))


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

    def test_no_key_comes_from_the_camera(self):
        for name, recipe in look_rig.LIGHTING.items():
            if recipe["angle"] is not None:
                self.assertTrue(45.0 <= recipe["angle"] <= 150.0, name)
        camera = look_rig.place_camera(*BOXES["cup"], "product")
        lights = {light["name"]: light for light in look_rig.studio_lights(camera)}
        self.assertEqual(set(lights), {"key", "fill", "rim"})
        self.assertTrue(30.0 <= lights["key"]["angle_from_camera"] <= 60.0)
        self.assertLess(lights["fill"]["stops"], lights["key"]["stops"])
        self.assertGreater(lights["rim"]["angle_from_camera"], 120.0)
        for light in lights.values():       # each above the subject's centre, aimed at it
            self.assertGreater(light["position"][1], camera["target"][1])
            self.assertLess(light["rotate"][0], 0.0)

    def test_a_low_sun_is_warmer_than_a_high_one(self):
        low, high = look_rig.sun_colour(4.0), look_rig.sun_colour(70.0)
        self.assertLess(low[2], high[2])
        self.assertLess(low[1], high[1])


class GroundAndHaze(unittest.TestCase):
    def test_a_subject_alone_gets_a_ground(self):
        lo, hi = BOXES["cup"]
        self.assertTrue(look_rig.needs_ground(lo, hi, lo, hi))

    def test_a_subject_on_a_floor_does_not(self):
        lo, hi = BOXES["tower"]
        self.assertFalse(look_rig.needs_ground(lo, hi, (-200.0, 0.0, -200.0), (200.0, 30.0, 200.0)))

    def test_a_scene_that_stops_above_the_base_is_no_ground(self):
        lo, hi = (-1.0, 0.0, -1.0), (1.0, 2.0, 1.0)
        self.assertTrue(look_rig.needs_ground(lo, hi, (-50.0, 1.0, -50.0), (50.0, 9.0, 50.0)))

    def test_a_terrain_is_its_own_ground(self):
        lo, hi = BOXES["valley"]
        self.assertFalse(look_rig.needs_ground(lo, hi, lo, hi))

    def test_haze_takes_about_a_tenth_of_the_light_to_the_subject(self):
        for distance in (2.0, 50.0, 2000.0):
            kept = math.exp(-look_rig.haze_density(distance) * distance)
            self.assertTrue(0.85 <= kept <= 0.93, kept)


if __name__ == "__main__":
    unittest.main()
