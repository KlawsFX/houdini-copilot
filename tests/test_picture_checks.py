"""Flicker and shot checks: the arithmetic here, and the reading of real files
where numpy and OpenImageIO are (hython -m unittest tests.test_picture_checks).
"""

from __future__ import annotations

import math
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())  # never the real one

from houdini_copilot_bridge import picture_checks as checks  # noqa: E402

try:
    import hou
    import numpy
    import OpenImageIO as oiio
    from houdini_copilot_bridge.handlers import picture_check_handlers as handlers
except ImportError:
    handlers = None

N = checks.COLUMNS * checks.ROWS


def flat(level: float) -> list:
    return [(level, level, level)] * N


def spot(level: float, block: int, value: float) -> list:
    blocks = flat(level)
    blocks[block] = (value, value, value)
    return blocks


class Pops(unittest.TestCase):
    def test_a_one_frame_jump_is_found_and_motion_is_not(self):
        frames = {n: flat(10.0 + 5 * n) for n in range(1, 8)}      # a fade
        self.assertEqual(checks.pops(frames)["pops"], [])
        frames[4] = spot(30.0, 50, 90.0)
        worst = checks.pops(frames)["pops"][0]
        self.assertEqual(worst[1:], [4, 2, 1])
        self.assertAlmostEqual(worst[0], 55.0)

    def test_only_pops_worse_than_the_approved_version_count(self):
        frames = {n: flat(20.0) for n in range(1, 8)}
        frames[3] = spot(20.0, 0, 60.0)
        self.assertEqual(checks.pops(frames, dict(frames))["pops"], [])
        worse = dict(frames)
        worse[5] = spot(20.0, 7, 70.0)
        found = checks.pops(worse, frames)["pops"]
        self.assertEqual([p[1] for p in found], [5])

    def test_black_repeated_and_missing_frames(self):
        frames = {1: flat(20.0), 2: flat(20.0), 3: flat(0.0)}
        self.assertEqual(checks.oddities(frames, [1, 2, 3, 4]),
                         {"missing": [4], "black": [3], "same_as_the_one_before": [2]})

    def test_the_rhythm_of_a_torch(self):
        values = [1 + 0.2 * math.sin(2 * math.pi * 6 * n / 24) + 0.01 * n
                  for n in range(96)]
        found = checks.rhythm(values, 24.0)
        self.assertAlmostEqual(found["flickers_per_second"], 6.0, delta=0.3)
        self.assertGreater(found["swing_percent"], 5)
        steady = checks.rhythm([1 + 0.01 * n for n in range(96)], 24.0)
        self.assertLess(steady["swing_percent"], 0.5)


class OverTheRun(unittest.TestCase):
    def test_a_jump_that_stays_is_found_and_motion_and_a_pop_are_not(self):
        frames = {n: flat(20.0 + 2 * n) for n in range(1, 12)}      # a fade
        self.assertEqual(checks.steps(frames), [])
        frames[4] = spot(28.0, 9, 90.0)                             # one frame only
        self.assertEqual(checks.steps(frames), [])
        for n in range(7, 12):                                      # a join
            frames[n] = flat(60.0 + 2 * n)
        found = checks.steps(frames)
        self.assertEqual([row[1:3] for row in found], [[7, 1.0]])
        self.assertEqual(checks.steps(frames, dict(frames)), [])

    def test_a_cooling_fire_shows_in_the_run(self):
        colours = [(1.0, 0.5 - 0.004 * n, 0.1) for n in range(96)]
        run = checks.over_time(list(range(1001, 1097)), colours, [0.0] * 96)
        self.assertEqual(len(run["frames"]), 12)
        self.assertGreater(run["red_over_green"][-1], run["red_over_green"][0] * 2)
        self.assertLess(run["brightness"][-1], run["brightness"][0])
        self.assertNotIn("white_percent", run)
        self.assertIsNone(checks.over_time([1, 2, 3], colours[:3], [0.0] * 3))


class Match(unittest.TestCase):
    def shot(self, name, light, black=4.0, rg=1.0, **more) -> dict:
        return {"name": name, "light": light, "black": black, "shadow_rg": rg,
                "shadow_bg": 1.0, **more}

    def test_one_wall_lit_eight_times_apart_is_told(self):
        report = checks.match([
            self.shot("a", 0.2, light_on_surface=0.3, surface=0.1),
            self.shot("b", 0.2, light_on_surface=2.46, surface=0.1),
            self.shot("c", 0.2, light_on_surface=0.33, surface=0.1)])
        self.assertEqual(report["compared_by"], "light_on_surface")
        self.assertEqual(len(report["notes"]), 1)
        self.assertIn("b: light on the surface is 7.45 times", report["notes"][0])

    def test_black_and_shadow_colour(self):
        report = checks.match([self.shot("a", 0.2), self.shot("b", 0.2),
                               self.shot("c", 0.2, black=20.0, rg=1.4)])
        self.assertEqual(len(report["notes"]), 2)
        same = checks.match([self.shot("a", 0.2), self.shot("b", 0.21)])
        self.assertEqual(same["notes"], ["no shot stands apart from the others"])


@unittest.skipIf(handlers is None, "needs hython: hou, numpy, OpenImageIO")
class Files(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, True)

    def exr(self, name, level, patch=None, albedo=None) -> str:
        path = str(self.work / name)
        pixels = numpy.full((54, 96, 3), level, dtype=numpy.float32)
        if patch:
            pixels[20:30, 40:50] = patch
        specs = [oiio.ImageSpec(96, 54, 3, "half")]
        if albedo is not None:
            spec = oiio.ImageSpec(96, 54, 3, "half")
            spec.channelnames = ("albedo.R", "albedo.G", "albedo.B")
            spec.attribute("oiio:subimagename", "albedo")
            specs.append(spec)
        specs[0].attribute("oiio:subimagename", "C")
        out = oiio.ImageOutput.create(path)
        out.open(path, tuple(specs))
        out.write_image(pixels)
        if albedo is not None:
            out.open(path, specs[1], "AppendSubimage")
            out.write_image(numpy.full((54, 96, 3), albedo, dtype=numpy.float32))
        out.close()
        return path

    def test_a_pop_in_an_exr_sequence(self):
        for n in range(1, 17):
            self.exr(f"a.{n:04d}.exr", 0.2, patch=1.0 if n == 9 else None)
            self.exr(f"ok.{n:04d}.exr", 0.2)
        report = handlers._check_flicker(
            frames=str(self.work / "a.####.exr"), start=1, end=17,
            approved=str(self.work / "ok.$F4.exr"), region=[40, 20, 50, 30])
        self.assertEqual(report["pops"][0]["frame"], 9)
        x, y = report["pops"][0]["around_pixel"]
        self.assertTrue(38 <= x <= 52 and 18 <= y <= 32, (x, y))
        self.assertEqual(report["missing"], [17])
        self.assertGreater(report["brightness"]["swing_percent"], 10)
        self.assertEqual(report["approved_brightness"]["swing_percent"], 0.0)

    def test_the_light_on_a_wall_in_two_shots(self):
        dim = self.exr("one.exr", 0.15, albedo=0.5)
        bright = self.exr("two.exr", 0.9, albedo=0.5)
        report = handlers._match_shots(shots=[
            {"name": "one", "file": dim, "region": [0, 0, 30, 30]},
            {"name": "two", "file": bright, "region": [0, 0, 30, 30]}])
        self.assertEqual([round(s["light_on_surface"], 1) for s in report["shots"]],
                         [0.3, 1.8])
        self.assertTrue(report["notes"][0].startswith("one: light on the surface"))


if __name__ == "__main__":
    unittest.main()
