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

    def test_a_shot_is_layers_light_and_lens_and_each_has_a_playbook(self):
        prompt = policy.SYSTEM_PROMPT
        section = prompt[prompt.index("## A finished shot"):
                         prompt.index("## A finished model")]
        for words in ("- Layers.", "- Light.", "- Lens.", "In TEACH"):
            self.assertIn(words, section)
        slugs = {book["slug"] for book in playbooks.all_playbooks()}
        for slug in ("layering-fx", "set-dressing", "lighting-scenes",
                     "cinematography"):
            self.assertIn(f"`{slug}`", section)
            self.assertIn(slug, slugs)
            # Asked for by name, each one comes back and not a neighbour.
            title = next(b["title"] for b in playbooks.all_playbooks()
                         if b["slug"] == slug)
            self.assertTrue(playbooks.get(slug).startswith(f"# {title}"))

    def test_a_model_has_a_playbook_per_kind_and_a_gate(self):
        prompt = policy.SYSTEM_PROMPT
        section = prompt[prompt.index("## A finished model"):
                         prompt.index("## Lighting, materials and rendering")]
        for words in ("three passes", "- Edges.", "- The gate.", "- For destruction"):
            self.assertIn(words, section)
        # In Teach the gate is the lesson: the learner's own report.
        self.assertIn("For a model they made, run check_model", prompt)
        # The gate is a tool the model can call in every mode.
        self.assertIn("`check_model`", section)
        # The kinds are named once, in the playbook list, to keep the
        # prompt under the Windows command-line limit.
        self.assertIn("`modeling-*`", section)
        self.assertIn("`modeling-finish`", section)
        # A model made to be destroyed has its own playbook and its own answer.
        self.assertIn("`modeling-fracture-ready`", section)
        self.assertIn("`fracture_ready`", section)
        self.assertIn("check_model", policy.READ_ONLY)
        self.assertNotIn("check_model", policy.HIDDEN)
        slugs = {book["slug"] for book in playbooks.all_playbooks()}
        for slug in ("modeling-hard-surface", "modeling-organic",
                     "modeling-curves", "modeling-architecture",
                     "modeling-finish", "modeling-fracture-ready"):
            self.assertIn(slug, slugs)
            title = next(b["title"] for b in playbooks.all_playbooks()
                         if b["slug"] == slug)
            self.assertTrue(playbooks.get(slug).startswith(f"# {title}"))
            # Every kind of model ends at the same gate.
            self.assertIn("check_model", playbooks.get(slug), slug)

    def test_the_look_playbooks_stay_short(self):
        for book in playbooks.all_playbooks():
            self.assertLessEqual(len(book["when"]), 190, book["slug"])
            self.assertLessEqual(len(book["body"]), 6500, book["slug"])

    def test_the_terrain_playbook_has_the_recipe(self):
        text = playbooks.get("terrain")
        self.assertIn("## A realistic landscape", text)
        self.assertIn("Wire both outputs", text)
        self.assertIn("Pack and Instance", text)


class CheckShot(unittest.TestCase):
    """check_shot measures the light and lens as they stand; setup_look_rig
    can be told which camera is the shot's."""

    HANDLERS = (ROOT / "houdini" / "scripts" / "python" / "houdini_copilot_bridge"
                / "handlers" / "look_handlers.py")

    def test_it_is_hidden_and_read_only_like_the_other_measured_checks(self):
        for name in ("check_scatter", "check_sim", "check_motion", "check_reference"):
            self.assertIn(name, policy.HIDDEN)
        self.assertIn("check_shot", policy.ALL_TOOLS)
        self.assertIn("check_shot", policy.READ_ONLY)
        self.assertIn("check_shot", policy.HIDDEN)
        for mode in (policy.ASK, policy.TEACH, policy.BUILD):
            self.assertNotIn("mcp__houdini__check_shot", policy.allowed_tools(mode))
            self.assertIn("mcp__houdini__use_read_tool", policy.allowed_tools(mode))
        # Ask and Teach may run it: only READ_ONLY tools are allowed there.
        self.assertIn("mcp__houdini__check_shot", policy.allowed_tools(policy.ASK, lean=False))

    def test_the_bridge_command_the_tool_and_more_tools_agree(self):
        import asyncio
        sys.path.insert(0, str(ROOT / "tools" / "mcp"))
        try:
            from houdini_copilot_mcp import tools as _registered  # noqa: F401
        except ModuleNotFoundError as missing:    # hython has no `mcp` package
            self.skipTest(str(missing))
        from houdini_copilot_mcp import server
        from houdini_copilot_mcp.tools import more
        self.assertIn('register_handler("workflow.check_shot"',
                      self.HANDLERS.read_text(encoding="utf8"))
        tool = (ROOT / "tools" / "mcp" / "houdini_copilot_mcp" / "tools" / "realism.py"
                ).read_text(encoding="utf8")
        self.assertIn('bridge.execute("workflow.check_shot"', tool)
        self.assertIn("check_shot [read]", asyncio.run(more.describe()))
        listed = {t.name: t for t in asyncio.run(server.mcp.list_tools())}
        self.assertEqual(sorted(listed["check_shot"].inputSchema["properties"]),
                         ["context", "ignore", "subject"])
        self.assertIn("camera", listed["setup_look_rig"].inputSchema["properties"])
        self.assertNotIn("camera", listed["setup_look_rig"].inputSchema.get("required", []))

    def test_the_prompt_says_to_pass_the_camera_and_to_run_it_before_the_shot_is_done(self):
        prompt = policy.SYSTEM_PROMPT
        section = prompt[prompt.index("## A finished shot"):
                         prompt.index("## A finished model")]
        self.assertIn("as `camera`", section)
        self.assertIn("`check_shot`", section)
        self.assertIn("before the shot is done", section)

    def test_the_playbooks_say_where_it_fits_and_that_solar_azimuth_is_not_the_angle(self):
        books = {b["slug"]: b["body"] for b in playbooks.all_playbooks()}
        for slug in ("lighting-scenes", "cinematography", "lighting"):
            self.assertIn("`check_shot`", books[slug], slug)
            self.assertIn("use_read_tool", books[slug], slug)
        self.assertIn("angle_from_camera_deg", books["lighting-scenes"])
        self.assertIn("It is not the recipe angle", books["lighting-scenes"])
        # Rules a shorter text must not lose: what a flat picture looks like,
        # and that fog does not show in a GL capture.
        for words in ("a fill as strong as the key", "One shadow direction",
                      "Karma only, not GL"):
            self.assertIn(words, books["lighting-scenes"])
        for words in ("full_frame_focal_mm", "subject_fills_frame", "focus_minus_distance_m",
                      "capture_camera"):
            self.assertIn(words, books["cinematography"])
        # The rig's own playbook lines say how to light for the shot's camera.
        self.assertIn("`camera`", books["lighting-scenes"])
        self.assertIn("`camera`", books["cinematography"])

    def test_the_rig_takes_a_camera_and_never_picks_one_itself(self):
        source = self.HANDLERS.read_text(encoding="utf8")
        self.assertIn('camera: str = "",', source)
        # The scene's own camera is read where it stands; the plan gets it as `given`.
        self.assertIn("given = _given_camera(read, own) if own else None", source)
        # Without one, the reply names each camera with the key's angle for it.
        self.assertIn('result["scene_cameras"]', source)
        self.assertIn("if plan[\"given\"] is None:", source)


if __name__ == "__main__":
    unittest.main()
