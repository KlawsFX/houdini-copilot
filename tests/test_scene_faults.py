"""Faults the scene checks report. Needs Houdini:

    hython -m unittest tests.test_scene_faults
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())  # never the real one

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))

try:
    import hou
except ImportError:
    hou = None

if hou is not None:
    from houdini_copilot_bridge.handlers import (cache_handlers, geometry_handlers,
                                                 graph_handlers, realism_handlers)

WALL = """
import random
r = random.Random(3)
g = hou.pwd().geometry()
for i in range(3000):
    x = 1.0 if i < 600 else r.uniform(-1, 1)
    g.createPoint().setPosition((x, r.random() * 0.2 + hou.frame() * 0.001, r.uniform(-1, 1)))
"""


@unittest.skipIf(hou is None, "needs Houdini")
class SceneFaults(unittest.TestCase):
    def setUp(self):
        hou.hipFile.clear(suppress_save_prompt=True)
        self.geo = hou.node("/obj").createNode("geo", "geo1")
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, True)

    def test_a_variable_that_swallows_the_name_after_it(self):
        cache = self.geo.createNode("filecache::2.0", "cache")
        cache.parm("basename").set("splash.$F4_name")
        found = graph_handlers.verify_network(self.geo.path())
        self.assertIn("write ${F4}_", found["path_faults"][0])
        cache.parm("basename").set("splash_${F4}_name")
        self.assertNotIn("path_faults", graph_handlers.verify_network(self.geo.path()))

    def test_many_sided_faces_without_normals(self):
        circle = self.geo.createNode("circle")
        circle.parm("type").set("poly")
        circle.parm("divs").set(8)
        notes = geometry_handlers._check_model(node_path=circle.path())["notes"]
        self.assertTrue(any("more than four corners" in note for note in notes), notes)
        normal = self.geo.createNode("normal")
        normal.setInput(0, circle)
        notes = geometry_handlers._check_model(node_path=normal.path())["notes"]
        self.assertFalse(any("more than four corners" in note for note in notes), notes)

    def test_caches_are_listed_by_size(self):
        for name, size in (("small", 10), ("large", 3_000_000)):
            cache = self.geo.createNode("filecache::2.0", name)
            path = self.work / f"{name}.bgeo"
            path.write_bytes(b"x" * size)
            cache.parm("filemethod").set("explicit")
            cache.parm("file").set(path.as_posix())
        found = cache_handlers._list_caches(root_path=self.geo.path())
        self.assertEqual([c["node_path"].rsplit("/", 1)[-1] for c in found["caches"]],
                         ["large", "small"])
        self.assertAlmostEqual(found["total_gb"], 0.003, places=3)

    def test_water_against_a_wall(self):
        python = self.geo.createNode("python")
        python.parm("python").set(WALL)
        report = realism_handlers._check_sim(node_path=python.path(), start=1, end=6, samples=3)
        self.assertEqual(list(report["against_walls"]), ["+x"])
        self.assertTrue(any("domain wall" in note for note in report["notes"]))


if __name__ == "__main__":
    unittest.main()
