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
        self.assertEqual(look_rig.stands_on([0.0, None, 0.0], 2.0, 0.0), "ground")
        self.assertEqual(look_rig.stands_on([-0.8], 30.0, 19.0), "ground")      # sunk into a hill
        self.assertEqual(look_rig.stands_on([40.0, 41.0], 2.0, 40.0), "air")    # a bird over land
        self.assertEqual(look_rig.stands_on([None] * 5, 2.0, 0.0), "nothing")   # alone at the floor
        self.assertEqual(look_rig.stands_on([None] * 5, 10.0, 2000.0), "air")   # an aircraft

    def test_only_something_wide_and_low_is_its_own_ground(self):
        self.assertTrue(look_rig.is_terrain((1800.0, 240.0, 1400.0)))
        self.assertTrue(look_rig.is_terrain((400.0, 0.0, 400.0)))
        for size in ((60.0, 12.0, 20.0), (25.0, 4.0, 3.0), (30.0, 10.0, 35.0), (0.3, 0.001, 0.2)):
            self.assertFalse(look_rig.is_terrain(size), size)   # a building, a train, a plane, paper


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
        self.assertEqual(near["rotate"], key["rotate"])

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


if __name__ == "__main__":
    unittest.main()
