"""The shot list's locks (houdini_copilot.shots): approved and locked files are
not written again."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "houdini" / "scripts" / "python"))


class ShotLocks(unittest.TestCase):
    def test_approved_and_locked_files_are_refused_whatever_the_frame_mark(self):
        from houdini_copilot import shots

        folder = tempfile.mkdtemp()
        shots.save(folder, {"shots": [{"name": "s01", "from": 1, "to": 4, "approved": True,
                                       "files": ["render/s01.$F4.exr"]},
                                      {"name": "s02", "from": 5, "to": 8,
                                       "files": ["render/s02.$F4.exr"]}],
                            "locked": ["$HIP/final/*"]})
        render = folder.replace("\\", "/") + "/render/"
        with self.assertRaisesRegex(ValueError, "shot s01 is approved"):
            shots.refuse([render + "s01.0003.exr"], folder)
        with self.assertRaisesRegex(ValueError, "locked"):
            shots.refuse(["final/film.mp4"], folder)
        self.assertTrue(shots.hits([render + "s01.####.exr"], folder))
        shots.refuse([render + "s02.0005.exr", render + "s01_v2.0001.exr"], folder)


if __name__ == "__main__":
    unittest.main()
