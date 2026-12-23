"""The measured checks of realism: what a scatter, a move and a simulation
measure like. No Houdini: the handlers read the scene, these read lists.

    .venv/Scripts/python.exe -m unittest tests.test_realism_stats -v
"""

from __future__ import annotations

import asyncio
import math
import os
import random
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
sys.path.insert(0, str(ROOT / "tools" / "mcp"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())

from houdini_copilot import playbooks, policy  # noqa: E402
from houdini_copilot_bridge import motion_stats, scatter_stats  # noqa: E402

REPORTS = ("check_scatter", "check_sim", "check_motion")


def grid(side: int, step: float = 1.0):
    return [(i * step, 0.0, j * step) for i in range(side) for j in range(side)]


def loose(count: int, wide: float, seed: int = 3):
    rng = random.Random(seed)
    return [(rng.uniform(0, wide), 0.0, rng.uniform(0, wide)) for _ in range(count)]


class Scatter(unittest.TestCase):
    def test_a_beginners_scatter_shows_in_every_number(self):
        points = grid(20)
        rep = scatter_stats.report(
            points, sizes=[1.0] * 400, variants=["box"] * 400, yaws=[0.0] * 400,
            leans=[0.0] * 400, radii=[0.4] * 400, offsets=[0.2] * 400)
        self.assertEqual(rep["count"], 400)
        self.assertAlmostEqual(rep["area_m2"], 361.0)
        self.assertAlmostEqual(rep["per_m2"], 400 / 361.0, places=3)
        self.assertEqual(rep["spacing"]["median"], 1.0)
        self.assertGreater(rep["spacing"]["evenness"], 1.8)       # a grid
        self.assertEqual(rep["sizes"]["bands"], {"1 to 2": 400})
        self.assertEqual((rep["facing_one_way"], rep["lean"]["upright"]), (1.0, 1.0))
        self.assertEqual((rep["overlapping"], rep["ground"]["floating"]), (0.0, 1.0))
        said = " | ".join(rep["notes"])
        for words in ("evenly spaced", "every copy is the same size", "one variant",
                      "all face the same way", "exactly upright", "100% of copies float"):
            self.assertIn(words, said)

    def test_a_dressed_scatter_draws_no_note(self):
        rng = random.Random(5)
        points = loose(600, 40.0)
        sizes = [rng.choice((3.0, 1.0, 1.0, 0.3, 0.3, 0.3, 0.3)) * rng.uniform(0.7, 1.4)
                 for _ in points]
        rep = scatter_stats.report(
            points, sizes=sizes, variants=[rng.randrange(3) for _ in points],
            yaws=[rng.uniform(0, 360) for _ in points],
            leans=[rng.uniform(1, 9) for _ in points],
            offsets=[-0.01 * s for s in sizes])
        self.assertEqual(rep["notes"], [])
        self.assertAlmostEqual(rep["spacing"]["evenness"], 1.0, delta=0.12)   # random
        self.assertGreater(rep["sizes"]["spread"], 10)
        self.assertGreaterEqual(len(rep["sizes"]["bands"]), 3)
        self.assertEqual(sum(rep["sizes"]["bands"].values()), 600)
        self.assertEqual(rep["variants"]["kinds"], 3)
        self.assertLess(rep["facing_one_way"], 0.2)
        self.assertEqual((rep["ground"]["floating"], rep["ground"]["buried"]), (0.0, 0.0))
        self.assertAlmostEqual(rep["same_variant_neighbours"]["share"],
                               rep["same_variant_neighbours"]["by_chance"], delta=0.1)

    def test_evenness_tells_a_grid_from_chance_from_clumps(self):
        def evenness(points):
            return scatter_stats.report(points)["spacing"]["evenness"]

        rng = random.Random(9)
        clumps = [(cx + rng.gauss(0, 0.3), 0.0, cz + rng.gauss(0, 0.3))
                  for cx, cz in ((5, 5), (30, 8), (12, 33), (35, 35)) for _ in range(60)]
        self.assertGreater(evenness(grid(15)), 1.8)
        self.assertAlmostEqual(evenness(loose(500, 30.0)), 1.0, delta=0.12)
        self.assertLess(evenness(clumps), 0.4)

    def test_the_nearest_neighbour_is_the_nearest(self):
        points = [(p[0], p[2]) for p in loose(300, 10.0, seed=11)]
        found = scatter_stats.nearest(points)
        for i, (x, z) in enumerate(points):
            best = min((math.hypot(x - a, z - b), j) for j, (a, b) in enumerate(points) if j != i)
            self.assertAlmostEqual(found[i][0], best[0])
            self.assertEqual(found[i][1], best[1])
        self.assertEqual(scatter_stats.nearest([(0.0, 0.0)]), [(math.inf, -1)])

    def test_variants_in_blocks_and_copies_inside_each_other(self):
        points = grid(12)
        blocks = ["a" if p[0] < 6 else "b" for p in points]
        rep = scatter_stats.report(points, variants=blocks)
        self.assertGreater(rep["same_variant_neighbours"]["share"], 0.9)
        self.assertEqual(rep["same_variant_neighbours"]["by_chance"], 0.5)
        self.assertIn("the variants sit in blocks", " | ".join(rep["notes"]))
        rep = scatter_stats.report(points, radii=[1.5] * len(points))
        self.assertEqual(rep["overlapping"], 1.0)
        self.assertEqual(scatter_stats.report(points, radii=[0.5] * len(points))["overlapping"],
                         0.0)

    def test_how_copies_sit_on_the_ground(self):
        points = loose(100, 20.0)
        sizes = [1.0] * 100
        rep = scatter_stats.report(points, sizes=sizes,
                                   offsets=[0.5] * 10 + [-0.4] * 20 + [-0.03] * 60 + [None] * 10)
        ground = rep["ground"]
        self.assertEqual(ground["measured"], 90)
        self.assertAlmostEqual(ground["floating"], 10 / 90, places=3)
        self.assertAlmostEqual(ground["buried"], 20 / 90, places=3)
        self.assertAlmostEqual(ground["sunk"], 80 / 90, places=3)
        self.assertEqual((ground["highest"], ground["lowest"]), (0.5, -0.4))
        said = " | ".join(rep["notes"])
        self.assertIn("11% of copies float above the ground, the highest by 0.5 m", said)
        self.assertIn("22% of copies are buried by more than a quarter of their size", said)
        rep = scatter_stats.report(points, offsets=[None] * 100)
        self.assertIn("no ground lies under", rep["notes"][-1])

    def test_little_or_nothing_to_measure(self):
        self.assertEqual(scatter_stats.report([])["notes"], ["no copies"])
        one = scatter_stats.report([(1.0, 0.0, 2.0)], sizes=[2.0])
        self.assertEqual((one["count"], one["notes"]), (1, []))
        self.assertNotIn("spacing", one)
        line = scatter_stats.report([(float(i), 0.0, 0.0) for i in range(6)])
        self.assertNotIn("per_m2", line)                 # no area along a line
        self.assertEqual(line["spacing"]["median"], 1.0)


def fall(gravity: float, frames: int = 30, fps: float = 24.0, height: float = 20.0, floor=None):
    track = []
    for frame in range(1, frames + 1):
        t = (frame - 1) / fps
        y = height - 0.5 * gravity * t * t
        track.append((frame, (0.0, y if floor is None else max(floor, y), 0.0)))
    return track


class Motion(unittest.TestCase):
    def test_a_free_fall_is_measured_against_gravity(self):
        rep = motion_stats.kinematics(fall(9.81), 24.0)
        self.assertAlmostEqual(rep["fall"]["acceleration"], 9.81, places=2)
        self.assertEqual(rep["fall"]["of_gravity"], 1.0)
        self.assertEqual(rep["notes"], [])
        slow = motion_stats.kinematics(fall(2.0), 24.0)
        self.assertEqual(slow["fall"]["of_gravity"], 0.2)
        self.assertIn("it falls at 2.00 m/s2, 20% of gravity", slow["notes"][0])
        fast = motion_stats.kinematics(fall(40.0), 24.0)
        self.assertIn("4.1 times gravity", fast["notes"][0])
        # The same fall at another frame rate reads the same.
        self.assertAlmostEqual(motion_stats.kinematics(fall(9.81, fps=60.0), 60.0)
                               ["fall"]["acceleration"], 9.81, places=2)

    def test_a_landing_that_stops_dead(self):
        rep = motion_stats.kinematics(fall(9.81, frames=60, floor=0.5), 24.0, ground=0.0,
                                      lowest=[p[1] - 0.5 for _, p in fall(9.81, frames=60, floor=0.5)])
        self.assertEqual(rep["ground"]["frames_below"], 0)
        self.assertEqual(len(rep["landings"]), 1)
        self.assertGreater(rep["landings"][0]["speed_in"], 5.0)
        self.assertEqual(rep["landings"][0]["speed_after"], 0.0)
        self.assertIn("is still the next frame", " | ".join(rep["notes"]))
        self.assertEqual(rep["fall"]["of_gravity"], 1.0)

    def test_under_the_ground_and_never_on_it(self):
        track = [(f, (f * 0.1, 1.0 - 0.05 * f, 0.0)) for f in range(1, 41)]
        rep = motion_stats.kinematics(track, 24.0, ground=0.0)
        self.assertEqual(rep["ground"]["frames_below"], 20)
        self.assertEqual(rep["ground"]["deepest"], 1.0)
        self.assertIn("1 m below the ground on 20 frame(s)", " | ".join(rep["notes"]))
        hover = motion_stats.kinematics([(f, (f * 0.1, 0.3, 0.0)) for f in range(1, 20)],
                                        24.0, ground=0.0)
        self.assertIn("never touches the ground: closest 0.3 m", " | ".join(hover["notes"]))
        # Without a ground height nothing is said about contact.
        self.assertNotIn("ground", motion_stats.kinematics(track, 24.0))

    def test_how_a_move_starts_and_stops(self):
        def ease(f):                                     # smooth step over frames 10 to 40
            u = min(1.0, max(0.0, (f - 10) / 30.0))
            return 6.0 * u * u * (3 - 2 * u)

        eased = motion_stats.kinematics([(f, (ease(f), 0.0, 0.0)) for f in range(1, 61)], 24.0)
        self.assertEqual(eased["notes"], [])
        self.assertLess(eased["start_speed_share"], 0.2)
        self.assertLess(eased["stop_speed_share"], 0.2)
        self.assertLess(eased["constant_velocity_share"], 0.5)
        self.assertAlmostEqual(eased["travel"], 6.0, places=3)
        linear = motion_stats.kinematics(
            [(f, (0.2 * min(30, max(0, f - 10)), 0.0, 0.0)) for f in range(1, 61)], 24.0)
        self.assertEqual(linear["constant_velocity_share"], 1.0)
        self.assertEqual((linear["start_speed_share"], linear["stop_speed_share"]), (1.0, 1.0))
        self.assertAlmostEqual(linear["speed"]["peak"], 4.8)
        self.assertEqual(len(linear["notes"]), 1)
        self.assertIn("constant velocity", linear["notes"][0])
        # Speeds up evenly, then stops in one frame.
        ram = motion_stats.kinematics(
            [(f, (0.01 * min(f, 30) ** 2, 0.0, 0.0)) for f in range(1, 50)], 24.0)
        self.assertIn("it stops from 100% of its top speed in one frame", " | ".join(ram["notes"]))
        self.assertNotIn("starts at", " | ".join(ram["notes"]))

    def test_nothing_moving_and_too_little_to_measure(self):
        still = motion_stats.kinematics([(f, (1.0, 2.0, 3.0)) for f in range(1, 10)], 24.0)
        self.assertEqual(still["notes"], ["it does not move over these frames"])
        self.assertEqual(still["travel"], 0.0)
        short = motion_stats.kinematics([(1, (0, 0, 0)), (2, (1, 0, 0))], 24.0)
        self.assertIn("fewer than three frames", short["notes"][0])

    def test_a_foot_that_slides_while_it_is_down(self):
        def foot(f, skate):
            phase = f / 12.0
            cycle = phase - math.floor(phase)
            if cycle > 0.5:                              # in the air, stepping forward
                return (math.floor(phase) * 0.6 + (cycle - 0.5) * 1.2,
                        math.sin((cycle - 0.5) * 2 * math.pi) * 0.15, 0.0)
            return (math.floor(phase) * 0.6 + skate * cycle, 0.0, 0.0)

        planted = motion_stats.contacts([(f, foot(f, 0.0)) for f in range(1, 49)], 0.0, 0.05, 24.0)
        skating = motion_stats.contacts([(f, foot(f, 0.6)) for f in range(1, 49)], 0.0, 0.05, 24.0)
        self.assertEqual((planted["slide"], planted["fastest_slide"]), (0.0, 0.0))
        self.assertGreater(planted["frames_down"], 20)
        self.assertGreaterEqual(planted["touchdowns"], 4)
        self.assertGreater(skating["slide"], 1.0)
        self.assertAlmostEqual(skating["fastest_slide"], 0.6 / 12 * 24, places=2)


def frame(number, **changes):
    base = {"frame": number, "points": 100, "size": [2.0, 4.0, 2.0], "centre": [0.0, 2.0, 0.0]}
    base.update(changes)
    return base


class Simulation(unittest.TestCase):
    def test_a_simulation_that_does_not_simulate(self):
        rep = motion_stats.simulation([frame(f) for f in (1, 8, 16, 24)], 24.0)
        self.assertFalse(rep["changes"])
        self.assertIn("nothing changes between frames 1 and 24", rep["notes"][0])
        short = motion_stats.simulation([frame(1)], 24.0)
        self.assertIn("fewer than two frames", short["notes"][0])

    def test_size_speed_and_fall(self):
        frames = [frame(1), frame(8, centre=[0.0, 1.8, 0.0], speed_max=6.0,
                                  fall={"acceleration": 9.81, "share": 0.8}),
                  frame(16, centre=[0.0, 1.0, 0.0], size=[6.0, 3.0, 6.0], speed_max=12.0,
                        fall={"acceleration": 9.81, "share": 0.6}),
                  frame(24, centre=[0.0, 0.5, 0.0], size=[8.0, 1.0, 8.0], speed_max=2.0)]
        rep = motion_stats.simulation(frames, 24.0)
        self.assertTrue(rep["changes"])
        self.assertEqual(rep["first_change"], 8)
        self.assertEqual(rep["size"], {"largest": 8.0, "frame": 24, "first": 4.0, "last": 8.0})
        self.assertEqual(rep["speed"], {"fastest": 12.0, "frame": 16, "per_frame": 0.5,
                                        "own_sizes_per_second": 1.5})
        self.assertEqual(rep["fall"], {"acceleration": 9.81, "of_gravity": 1.0,
                                       "share_of_points": 0.7})
        # 4 m tall: 0.9 s to fall its own height.
        self.assertEqual(rep["own_height_fall_seconds"], 0.9)
        self.assertEqual(rep["notes"], [])
        weak = [dict(f, fall={"acceleration": 3.0, "share": 1.0}) if "fall" in f else f
                for f in frames]
        self.assertIn("31% of gravity", motion_stats.simulation(weak, 24.0)["notes"][0])

    def test_volumes_and_how_many_voxels_the_fastest_part_crosses(self):
        def smoke(number, top, voxels=1000, speed=None):
            return frame(number, points=0, speed_max=speed, volumes={
                "density": {"voxels": voxels, "voxel_size": 0.1, "max": top},
                "vel": {"voxels": voxels, "voxel_size": 0.1, "max": speed}})

        rep = motion_stats.simulation(
            [smoke(1, 0.0, voxels=0), smoke(8, 1.2, 4000, 12.0), smoke(16, 2.5, 9000, 24.0)], 24.0)
        self.assertEqual(rep["volumes"]["density"], {
            "voxels_most": 9000, "voxels_last": 9000, "max": 2.5, "voxel_size": 0.1,
            "empty_frames": 1})
        self.assertEqual(rep["speed"]["voxels_per_frame"], 10.0)
        self.assertEqual(rep["notes"], [])
        empty = motion_stats.simulation(
            [smoke(1, 0.0, speed=1.0), smoke(8, 0.0, 2000, 2.0), smoke(16, 0.0, 3000, 3.0)], 24.0)
        self.assertIn("the density volume is empty on every frame read", empty["notes"])

    def test_everything_dying(self):
        rep = motion_stats.simulation([frame(1), frame(12, points=40), frame(24, points=0)], 24.0)
        self.assertEqual(rep["points"], {"first": 100, "most": 100, "last": 0})
        self.assertIn("no points are left on the last frame read", rep["notes"])


class Offered(unittest.TestCase):
    """The reports are hidden read-only tools, announced by their playbooks."""

    def test_the_reports_are_hidden_and_read_only(self):
        for name in REPORTS:
            self.assertIn(name, policy.HIDDEN)
            self.assertIn(name, policy.READ_ONLY)
        for mode in (policy.ASK, policy.TEACH, policy.BUILD):
            allowed = policy.allowed_tools(mode)
            self.assertIn("mcp__houdini__use_read_tool", allowed)
            for name in REPORTS:
                self.assertNotIn(f"mcp__houdini__{name}", allowed)

    def test_each_report_is_announced_by_a_playbook(self):
        books = {b["slug"]: b["body"] for b in playbooks.all_playbooks()}
        for name, slug in (("check_scatter", "set-dressing"), ("check_sim", "layering-fx"),
                           ("check_motion", "animation")):
            self.assertIn(f"`{name}`", books[slug], slug)
            self.assertIn("use_read_tool", books[slug], slug)

    def test_more_tools_describes_them(self):
        from houdini_copilot_mcp import tools as _registered  # noqa: F401
        from houdini_copilot_mcp.tools import more
        listing = asyncio.run(more.describe())
        for name in REPORTS:
            self.assertIn(f"{name} [read]", listing)
        card = asyncio.run(more.describe(name="check_motion"))
        self.assertIn('"call_with":"use_read_tool"', card)
        self.assertIn("ground", card)


    def test_requests_about_weight_and_scale_are_pointed_at_the_playbooks(self):
        for request, slug in (
                ("Build a ragdoll simulation for the character falling down the stairs", "animation"),
                ("Add secondary motion to the tail and ears of the fox rig", "animation"),
                ("The explosion should be at real scale, about thirty metres wide", "layering-fx")):
            self.assertIn(slug, playbooks.suggest(request), request)


if __name__ == "__main__":
    unittest.main()
