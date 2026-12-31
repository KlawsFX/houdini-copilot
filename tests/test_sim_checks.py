"""Faults of a simulation, measured. Needs numpy (hython has it):

    hython -m unittest tests.test_sim_checks
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())  # never the real one

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))

try:
    import numpy
    from houdini_copilot_bridge import sim_checks
except ImportError:
    numpy = None


@unittest.skipIf(numpy is None, "numpy is not installed here")
class SimChecks(unittest.TestCase):
    def test_a_field_cut_by_its_grid_is_found_and_a_round_one_is_not(self):
        z, y, x = numpy.mgrid[-10:11, -10:11, -10:11]
        ball = numpy.clip(8.0 - numpy.sqrt(x * x + y * y + z * z), 0.0, 1.0)
        self.assertEqual(sim_checks.cut_faces(sim_checks.faces(ball), 1.0), {})
        cut = ball[:, :14, :]                       # the top is sliced off
        self.assertEqual(list(sim_checks.cut_faces(sim_checks.faces(cut), 1.0)), ["+y"])

    def test_points_stacked_on_a_wall_are_found(self):
        spread = numpy.random.RandomState(1).uniform(-1.0, 1.0, (4000, 3))
        self.assertEqual(sim_checks.walls(spread), {})
        stacked = spread.copy()
        stacked[:600, 0] = 1.0
        self.assertEqual(list(sim_checks.walls(stacked)), ["+x"])
        self.assertEqual(sim_checks.walls(stacked[:100]), {})

    def test_checkered_velocity_flips_and_a_swirl_does_not(self):
        z, y, x = numpy.mgrid[0:24, 0:24, 0:24].astype(float)
        smooth = [numpy.sin(y / 6.0), numpy.cos(z / 6.0), numpy.sin(x / 6.0)]
        self.assertLess(sim_checks.flipping(smooth), 0.05)
        noisy = [part + 0.5 * ((x + y + z) % 2) for part in smooth]
        self.assertGreater(sim_checks.flipping(noisy), 0.5)
        self.assertIsNone(sim_checks.flipping([part * 0.0 for part in smooth]))


if __name__ == "__main__":
    unittest.main()
