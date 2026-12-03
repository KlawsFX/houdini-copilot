"""A `look` capture shows the scene well lit and without the grid, and puts
the user's viewport back exactly as it was. And realistic requests are told
what realistic takes. No Houdini: `hou` is a small fake.

    .venv/Scripts/python.exe -m unittest tests.test_look -v
"""

from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())

from houdini_copilot import playbooks, policy  # noqa: E402


class Settings:
    def __init__(self, log):
        self.log, self.values = log, {
            "lighting": "Normal", "ao": False, "grid": True}

    def lighting(self):
        return self.values["lighting"]

    def setLighting(self, value):
        self.log.append(("lighting", value))
        self.values["lighting"] = value

    def ambientOcclusion(self):
        return self.values["ao"]

    def setAmbientOcclusion(self, value):
        self.log.append(("ao", value))
        self.values["ao"] = value

    def displayOrthoGrid(self):
        return self.values["grid"]

    def setDisplayOrthoGrid(self, value):
        self.log.append(("grid", value))
        self.values["grid"] = value


class Plane:
    def __init__(self, log):
        self.log, self.visible = log, True

    def isVisible(self):
        return self.visible

    def setIsVisible(self, value):
        self.log.append(("plane", value))
        self.visible = value


def load_handlers():
    fake = SimpleNamespace(
        viewportLighting=SimpleNamespace(HighQualityWithShadows="HQShadows"),
        paneTabType=SimpleNamespace(SceneViewer="SceneViewer"),
    )
    # The file alone, with a stand-in dispatcher: importing the package would
    # load every handler module against the fake.
    dispatcher = SimpleNamespace(register_handler=lambda *args, **kwargs: None)
    path = (ROOT / "houdini" / "scripts" / "python" / "houdini_copilot_bridge"
            / "handlers" / "viewport_handlers.py")
    with mock.patch.dict(sys.modules, {
            "hou": fake, "houdini_copilot_bridge.dispatcher": dispatcher}):
        spec = importlib.util.spec_from_file_location("viewport_handlers_under_test", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


class Look(unittest.TestCase):
    def setUp(self):
        self.handlers = load_handlers()
        self.log = []
        self.settings = Settings(self.log)
        self.plane = Plane(self.log)
        self.pane = SimpleNamespace(
            curViewport=lambda: SimpleNamespace(settings=lambda: self.settings),
            referencePlane=lambda: self.plane)

    def test_a_look_capture_is_lit_and_has_no_grid(self):
        applied = []
        with self.handlers._look(self.pane, applied):
            self.assertEqual(self.settings.values,
                             {"lighting": "HQShadows", "ao": True, "grid": False})
            self.assertFalse(self.plane.visible)
        self.assertEqual(applied, ["lighting", "ambient occlusion",
                                   "no ortho grid", "no reference plane"])

    def test_the_viewport_is_put_back_even_when_the_capture_fails(self):
        with self.assertRaises(RuntimeError):
            with self.handlers._look(self.pane, []):
                raise RuntimeError("flipbook failed")
        self.assertEqual(self.settings.values,
                         {"lighting": "Normal", "ao": False, "grid": True})
        self.assertTrue(self.plane.visible)

    def test_a_setting_this_houdini_lacks_is_skipped(self):
        del Settings.setAmbientOcclusion
        try:
            applied = []
            with self.handlers._look(self.pane, applied):
                pass
            self.assertNotIn("ambient occlusion", applied)
            self.assertIn("lighting", applied)
        finally:
            Settings.setAmbientOcclusion = lambda self, value: None


class Realism(unittest.TestCase):
    def test_realistic_requests_are_told_what_realistic_takes(self):
        prompt = policy.SYSTEM_PROMPT
        self.assertIn("## Realistic results", prompt)
        for words in ("Real scale, in metres", "No stand-ins",
                      "labs::tree_trunk_generator", "`look` on"):
            self.assertIn(words, prompt)

    def test_the_terrain_playbook_has_the_recipe(self):
        text = playbooks.get("terrain")
        self.assertIn("## A realistic landscape", text)
        self.assertIn("Wire both outputs", text)
        self.assertIn("Pack and Instance", text)


if __name__ == "__main__":
    unittest.main()
