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

    def test_left_alone_the_key_crosses_the_face_the_camera_mostly_sees(self):
        # From each side: the face of a box the camera mostly sees, and the
        # one it sees edge on. The first is lit, the second models the form.
        faces = ((25.0, (0, 0, 1), (1, 0, 0)), (-25.0, (0, 0, 1), (-1, 0, 0)),
                 (65.0, (1, 0, 0), (0, 0, 1)), (115.0, (1, 0, 0), (0, 0, -1)),
                 (205.0, (0, 0, -1), (-1, 0, 0)), (-70.0, (-1, 0, 0), (0, 0, 1)))
        for view, broad, narrow in faces:
            camera = look_rig.place_camera(*BOXES["car"], "medium", view)
            side = look_rig.key_side(camera["view_from"])
            for name in ("midday", "afternoon", "golden_hour"):
                towards = self.sun(camera, name, side)
                flat = math.hypot(towards[0], towards[2])
                self.assertGreater(look_rig._dot(towards, broad) / flat, 0.6, (view, name))
                self.assertLess(look_rig._dot(towards, narrow), 0.0, (view, name))
        self.assertEqual([look_rig.key_side(view) for view in (0.0, 25.0, -25.0, 65.0, 115.0)],
                         ["left", "left", "right", "right", "left"])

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

    def test_land_with_hills_is_a_terrain_and_a_rug_is_not(self):
        self.assertTrue(look_rig.is_terrain((1000.0, 200.0, 1000.0)))       # a fifth as high as wide
        self.assertTrue(look_rig.lies_flat((1000.0, 200.0, 1000.0)))
        self.assertFalse(look_rig.is_flat((1000.0, 200.0, 1000.0)))
        self.assertFalse(look_rig.is_terrain((1000.0, 450.0, 1000.0)))      # a mountain face
        self.assertFalse(look_rig.is_terrain((150.0, 60.0, 150.0)))         # a block of flats
        self.assertFalse(look_rig.is_terrain((5.0, 0.02, 5.0)))             # a rug
        self.assertTrue(look_rig.lies_flat((5.0, 0.02, 5.0)))

    def test_most_of_the_subject_has_to_rest_on_something(self):
        on = look_rig.stands_on
        self.assertEqual(on([0.0, 0.0, 0.0, None, None], 2.0, 0.0), "ground")
        self.assertEqual(on([0.0, 0.0, None, None, None], 30.0, 0.0), "nothing")   # a prop under a corner
        self.assertEqual(on([0.0, 0.0, None, None, None], 30.0, 500.0), "air")
        self.assertEqual(on([0.09] * 5, 2.0, 0.0), "ground")                       # a gap of a twentieth
        self.assertEqual(on([0.11] * 5, 2.0, 0.0), "air")
        self.assertEqual(on([0.015] * 5, 0.1, 0.0), "ground")                      # 2 cm under a cup
        self.assertEqual(on([-2.4] * 5, 4.0, -2.4), "ground")                      # a boulder half buried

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

    def test_land_is_told_from_houses_and_buildings_by_its_own_top(self):
        hills = [0.0, 4.0, 9.0, 15.0, 30.0] * 5
        self.assertTrue(look_rig.is_terrain((120.0, 30.0, 120.0), hills, 0.0))
        self.assertTrue(look_rig.is_terrain((60.0, 20.0, 60.0), [1.0, 8.0, 14.0, 20.0, 5.0] * 5, 0.0))
        # A hall as wide and high: its roof never comes down near its base.
        self.assertFalse(look_rig.is_terrain((120.0, 30.0, 120.0), [30.0] * 25, 0.0))
        self.assertFalse(look_rig.is_terrain((120.0, 30.0, 120.0), [12.0, 30.0] * 12 + [30.0], 0.0))
        # Too steep for its width to be stood on.
        self.assertFalse(look_rig.is_terrain((60.0, 30.0, 60.0), [0.0, 30.0] * 12 + [5.0], 0.0))
        # Houses with streets between them: a quarter of it has no top.
        gaps = [6.0] * 18 + [None] * 7
        self.assertFalse(look_rig.is_terrain((60.0, 6.0, 60.0), gaps, 0.0))
        self.assertFalse(look_rig.is_terrain((60.0, 6.0, 60.0), [6.0] * 23 + [None] * 2, 0.0))
        self.assertFalse(look_rig.is_terrain((60.0, 6.0, 60.0), [], 0.0))
        # A train, a street front, a wall: long, not wide.
        for size in ((120.0, 4.0, 3.0), (68.0, 6.0, 10.0), (200.0, 12.0, 0.5)):
            self.assertFalse(look_rig.is_terrain(size), size)
            self.assertFalse(look_rig.is_terrain(size, self.FULL, 0.0), size)
        # The base is where it is, not at zero.
        self.assertTrue(look_rig.is_terrain((120.0, 30.0, 120.0), [h + 400.0 for h in hills], 400.0))
        self.assertFalse(look_rig.is_terrain((120.0, 30.0, 120.0), [h + 400.0 for h in hills], 0.0))
        self.assertFalse(look_rig.is_terrain((15.0, 0.1, 15.0), [0.1] * 25, 0.0))     # a patio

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

    def test_a_flat_roof_is_not_ground_and_a_slab_is(self):
        roof = [3.0] * 25
        self.assertFalse(look_rig.is_terrain((20.0, 3.0, 20.0), roof, 0.0))        # a bungalow
        self.assertFalse(look_rig.is_terrain((60.0, 8.0, 40.0), [8.0] * 25, 0.0))   # a supermarket
        self.assertFalse(look_rig.is_terrain((40.0, 5.0, 30.0), [5.0] * 25, 0.0))   # a low wide ship
        self.assertFalse(look_rig.is_terrain((200.0, 6.0, 200.0), [5.5] * 25, 0.0)) # a wood's crowns
        self.assertTrue(look_rig.is_terrain((60.0, 0.3, 60.0), [0.3] * 25, 0.0))    # a slab
        self.assertTrue(look_rig.is_terrain((400.0, 0.0, 400.0), [0.0] * 25, 0.0))  # a plane

    def test_streets_between_sheer_walls_are_a_town_not_land(self):
        town = [0.0, 45.0, 0.0, 50.0, 40.0] * 5
        self.assertTrue(look_rig.is_terrain((200.0, 58.0, 200.0), town, 0.0))           # by its top alone
        self.assertFalse(look_rig.is_terrain((200.0, 58.0, 200.0), town, 0.0, cliffs=8))
        self.assertTrue(look_rig.is_terrain((200.0, 58.0, 200.0), town, 0.0, cliffs=3))  # a canyon or two

    def test_a_round_island_and_land_with_a_lake_cut_out_are_land(self):
        hills = [0.0, 4.0, 9.0, 15.0, 30.0] * 5
        island = [None if index in (0, 4, 20, 24) else top for index, top in enumerate(hills)]
        self.assertTrue(look_rig.is_terrain((500.0, 30.0, 500.0), island, 0.0))     # 21 of 25
        lake = [None if index in (6, 7, 11) else top for index, top in enumerate(hills)]
        self.assertTrue(look_rig.is_terrain((1000.0, 30.0, 1000.0), lake, 0.0))
        half = [None if index % 2 else top for index, top in enumerate(hills)]
        self.assertFalse(look_rig.is_terrain((500.0, 30.0, 500.0), half, 0.0))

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

    def test_a_footprint_is_as_big_whichever_way_the_subject_faces(self):
        def turned(points, degrees):
            c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
            return [(x * c - z * s + 7.0, x * s + z * c - 3.0) for x, z in points]

        chair = [(-0.7, -0.4), (0.7, -0.4), (0.7, 0.4), (-0.7, 0.4), (0.1, 0.2)]
        flat = look_rig.footprint(chair)
        self.assertEqual((flat["turn"], flat["size"]), (0.0, (1.4, 0.8)))   # as its box
        self.assertEqual(flat["centre"], (0.0, 0.0))
        for degrees in (5.0, 10.0, 20.0, 33.3, 45.0, 89.0, 100.0, 160.0, 271.5):
            found = look_rig.footprint(turned(chair, degrees))
            self.assertAlmostEqual(max(found["size"]), 1.4, places=4, msg=degrees)
            self.assertAlmostEqual(min(found["size"]), 0.8, places=4, msg=degrees)
            self.assertAlmostEqual(found["centre"][0], 7.0, places=4, msg=degrees)
            self.assertAlmostEqual(found["centre"][1], -3.0, places=4, msg=degrees)
            self.assertTrue(0.0 <= found["turn"] < 90.0)
            # The rectangle's sides lie along the chair's.
            self.assertAlmostEqual((found["turn"] - degrees) % 90.0 % 89.9999, 0.0, delta=1e-3,
                                   msg=degrees)
            self.assertEqual(look_rig.pick_shot((found["size"][0], 0.9, found["size"][1])), "product")
        # The world's box of it turned 20 degrees is wider, and would pick another shot.
        xs, zs = zip(*turned(chair, 20.0))
        self.assertEqual(look_rig.pick_shot((max(xs) - min(xs), 0.9, max(zs) - min(zs))), "medium")
        # A round thing has no way it faces: the same size at any turn.
        disc = [(math.cos(math.radians(a)) * 3.0, math.sin(math.radians(a)) * 3.0)
                for a in range(0, 360, 5)]
        for degrees in (0.0, 12.0, 47.0):
            found = look_rig.footprint(turned(disc, degrees))
            self.assertAlmostEqual(found["size"][0], 6.0, delta=0.01)
            self.assertAlmostEqual(found["size"][1], 6.0, delta=0.01)
        # A line, and a single point.
        line = look_rig.footprint([(0.0, 0.0), (3.0, 4.0), (1.5, 2.0)])
        self.assertAlmostEqual(max(line["size"]), 5.0, places=4)
        self.assertAlmostEqual(min(line["size"]), 0.0, places=4)
        self.assertEqual(look_rig.footprint([(2.0, 5.0)])["size"], (0.0, 0.0))

    def test_square_on_to_a_face_the_key_comes_from_the_left_whatever_the_rounding(self):
        for view in (0.0, 90.0, -90.0, 180.0, 1e-7, -1e-7, 89.99999, 90.00001):
            self.assertEqual(look_rig.key_side(view), "left", view)
        self.assertEqual(look_rig.key_side(-0.5), "right")
        self.assertEqual(look_rig.key_side(0.5), "left")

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


if __name__ == "__main__":
    unittest.main()
