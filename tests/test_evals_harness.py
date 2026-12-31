"""The eval runner's bookkeeping (tests/run_evals.py), with made-up turns: a
turn that never ran is skipped rather than failed, repeats are counted, and
history.jsonl stays readable old and new. No model and no Houdini.

Run:  python -m unittest tests.test_evals_harness
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

_saved = dict(os.environ)
import run_evals  # noqa: E402  (sets HOUDINI_COPILOT_HOME for its own runs)
os.environ.clear()
os.environ.update(_saved)

LIMIT = "You've hit your session limit · resets 2:30pm (Europe/Athens)"


def turn(text="Done.", tools=3, is_error=False, result=True, **more):
    out = {"tools": [["create_node", False]] * tools,
           "result": {"text": text, "is_error": is_error, "turns": tools + 1,
                      "cost_usd": 0.1} if result else None}
    out.update(more)
    return out


def item(task, passed, infra="", seconds=10):
    return {"id": task, "mode": "build", "model": "auto", "passed": passed, "infra": infra,
            "checks": [["the turn finished", passed, ""], ["a check", passed, ""]],
            "seconds": seconds, "tool_calls": 0 if infra else 5, "tool_errors": 0,
            "turns": 1, "cost_usd": 0.0, "tools": [], "playbooks": [], "reply": "r"}


class InfraProblem(unittest.TestCase):
    def test_turns_that_never_ran(self):
        # The four tasks of out/evals/20261204-130349-auto that hit the limit:
        # three ended at once, one after 17 tool calls.
        self.assertIn("account limit", run_evals.infra_problem(
            turn(LIMIT, tools=0, is_error=True)))
        self.assertIn("account limit", run_evals.infra_problem(turn(LIMIT, tools=17)))
        self.assertIn("no result from the CLI", run_evals.infra_problem(
            turn(tools=0, result=False, problem="Error: not signed in")))
        self.assertIn("error before any tool call", run_evals.infra_problem(
            turn("API Error: 529", tools=0, is_error=True)))
        self.assertTrue(run_evals.infra_problem(
            turn("Claude usage limit reached. Your limit will reset at 5pm.", tools=0)))

    def test_real_failures_stay_failures(self):
        # A timeout comes after real work.
        self.assertEqual(run_evals.infra_problem(
            {"tools": [], "result": None, "problem": "timed out after 700s",
             "timed_out": True}), "")
        self.assertEqual(run_evals.infra_problem(turn("I built the wall.", tools=40)), "")
        self.assertEqual(run_evals.infra_problem(turn("Stopped: an error.", tools=4,
                                                      is_error=True)), "")
        # An Ask answer uses no tools and is not an error.
        self.assertEqual(run_evals.infra_problem(turn("The lift node has a typo.", tools=0)), "")
        # A long reply may mention a limit without being one.
        long_reply = "The rate limit of the emitter is set per frame. " * 10
        self.assertEqual(run_evals.infra_problem(turn(long_reply, tools=6)), "")


class Tally(unittest.TestCase):
    def test_passes_out_of_runs_without_the_skipped(self):
        rows = run_evals.tally([item("a", True), item("a", False), item("a", True),
                                item("b", False, "account limit: x"), item("c", True)])
        self.assertEqual(rows["a"], {"passed": 2, "runs": 3, "skipped": []})
        self.assertEqual(rows["b"], {"passed": 0, "runs": 0, "skipped": ["account limit: x"]})
        self.assertEqual(rows["c"]["passed"], 1)

    def test_a_single_run_writes_the_old_history_line(self):
        entry = run_evals.history_entry("r1", "sonnet", [item("a", True), item("b", False)])
        self.assertEqual(entry, {"run": "r1", "model": "sonnet",
                                 "tasks": {"a": True, "b": False}})

    def test_repeats_and_skips_are_recorded_beside_tasks(self):
        entry = run_evals.history_entry("r2", "auto", [
            item("a", True), item("a", False), item("a", True),
            item("b", False, "account limit: x"),
            item("c", True), item("c", True), item("c", False, "no result from the CLI: ")])
        self.assertEqual(entry["tasks"], {"a": False, "b": None, "c": True})
        self.assertEqual(entry["runs"], {"a": [2, 3], "c": [2, 2]})
        self.assertEqual(entry["skipped"], {"b": "account limit: x"})


class History(unittest.TestCase):
    OLD = [
        '{"run": "1", "model": "auto", "tasks": {"a": true, "b": true, "c": false}}',
        '{"run": "2", "model": "haiku", "tasks": {"a": false}}',
        '{"run": "3", "model": "auto", "tasks": {"b": false}}',
    ]

    def test_old_and_new_lines_read_together(self):
        new = json.dumps(run_evals.history_entry("4", "auto", [
            item("a", False, "account limit: x"), item("c", True), item("c", True)]))
        latest = run_evals.previous_results(self.OLD + ["", new], "auto")
        # a: the skipped run is passed over, so the last real result stands.
        self.assertEqual(latest, {"a": True, "b": False, "c": True})
        self.assertEqual(run_evals.previous_results(self.OLD, "haiku"), {"a": False})

    def test_the_real_history_file_still_reads(self):
        history = ROOT / "out" / "evals" / "history.jsonl"
        if not history.exists():
            self.skipTest("no eval history on this machine")
        lines = history.read_text(encoding="utf-8").splitlines()
        for model in ("sonnet", "haiku", "auto"):
            for passed in run_evals.previous_results(lines, model).values():
                self.assertIsInstance(passed, bool)


class RunTask(unittest.TestCase):
    """run_task with a stand-in Houdini (every query answers "nothing") and
    a stand-in turn: what the model is sent, and how the turn is filed."""

    class Houdini:
        def value(self, code, expression="1", timeout=150.0):
            return []

    def run_one(self, task_id, reply):
        task = next(t for t in run_evals.load_tasks() if t["id"] == task_id)
        sent = {}

        def fake_turn(houdini, mode, prompt, model, notes, timeout, extra=""):
            sent.update(prompt=prompt, extra=extra)
            return reply

        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(run_evals, "turn", fake_turn):
            item = run_evals.run_task(self.Houdini(), task, "sonnet", "",
                                      Path(folder) / "scene.hip")
        return item, sent

    def test_the_model_gets_the_playbooks_line(self):
        item, sent = self.run_one("shot_set_dressing", turn("Dressed.", tools=20))
        self.assertIn("[playbooks] set-dressing", sent["extra"])
        self.assertNotIn("[playbooks]", sent["prompt"])
        self.assertEqual(item["hinted"], ["set-dressing", "lighting-scenes"])
        self.assertEqual(item["infra"], "")

    def test_a_turn_stopped_by_the_account_is_filed_as_skipped(self):
        item, _ = self.run_one("model_lathe_bottle", turn(LIMIT, tools=0, is_error=True))
        self.assertFalse(item["passed"])
        self.assertTrue(item["infra"].startswith("account limit"))


class Report(unittest.TestCase):
    def write(self, results, before):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        with mock.patch.object(run_evals, "OUT", folder):
            text = run_evals.write_report(folder, "auto", results, before, [])
            line = (folder / "history.jsonl").read_text(encoding="utf-8").splitlines()[-1]
        saved = json.loads((folder / "results.json").read_text(encoding="utf-8"))
        return text, json.loads(line), saved

    def test_skipped_tasks_are_not_failures_or_regressions(self):
        results = [item("model_hard_surface", True),
                   item("shot_set_dressing", False),
                   item("model_lathe_bottle", False, "account limit: You've hit your session limit")]
        text, entry, saved = self.write(results, {"model_lathe_bottle": True,
                                                  "shot_set_dressing": True})
        self.assertIn("1 of 2 tasks passed", text)
        self.assertIn("1 skipped", text)
        self.assertIn("| model_lathe_bottle | SKIPPED |", text)
        self.assertIn("| shot_set_dressing | FAIL |", text)
        self.assertEqual(text.count("REGRESSED"), 1)        # only the real failure
        failures = text.split("## Failures")[1].split("## Skipped")[0]
        self.assertNotIn("model_lathe_bottle", failures)
        self.assertIn("- model_lathe_bottle: account limit", text.split("## Skipped")[1])
        self.assertEqual(entry["tasks"]["model_lathe_bottle"], None)
        self.assertEqual(saved[2]["infra"][:13], "account limit")

    def test_repeats_show_passes_out_of_runs(self):
        results = [item("staircase", True), item("staircase", False), item("staircase", True),
                   item("copy_boxes", True), item("copy_boxes", True), item("copy_boxes", True)]
        text, entry, _ = self.write(results, {})
        self.assertIn("| staircase | FAIL 2/3 |", text)
        self.assertIn("| copy_boxes | PASS 3/3 |", text)
        self.assertIn("5 of 6 runs passed", text)
        self.assertEqual(entry["runs"], {"staircase": [2, 3], "copy_boxes": [3, 3]})


class PreludeSurfaces(unittest.TestCase):
    """The prelude's surface list, read without Houdini (hou is stubbed)."""

    @classmethod
    def setUpClass(cls):
        import types
        saved = sys.modules.get("hou")
        sys.modules["hou"] = types.ModuleType("hou")
        try:
            cls.ns = {}
            source = (ROOT / "tests" / "evals" / "prelude.py").read_text(encoding="utf-8")
            exec(compile(source, "prelude", "exec"), cls.ns)
        finally:
            if saved is None:
                sys.modules.pop("hou", None)
            else:
                sys.modules["hou"] = saved

    def test_surfaces_become_polygons_but_volumes_and_polys_do_not(self):
        surfaces = set(self.ns["_SURFACES"])
        self.assertTrue({"Mesh", "NURBMesh", "BezierMesh", "Sphere", "Tube", "Circle",
                         "PolySoup"} <= surfaces)
        for kept in ("Poly", "Volume", "VDB", "PackedGeometry", "NURBCurve", "MetaBall"):
            self.assertNotIn(kept, surfaces)

    def test_every_surface_type_is_in_the_tessellation_snippet(self):
        for name in self.ns["_SURFACES"]:
            self.assertIn('"%s"' % name, self.ns["_TESSELLATE_VEX"])

    def test_a_failed_check_is_not_reported_as_an_error_of_its_own_detail(self):
        # shot_camera_lens in out/evals/20261207-230126-sonnet: the check was
        # false, and the detail read "SyntaxError: unterminated string literal"
        # because its helpers hold " == ".
        helpers = '(exec("def kind():\\n    return \'a\' == \'b\'", globals()), kind())[1]'
        rows = self.ns["run_checks"]([
            {"name": "helpers", "expr": helpers},
            {"name": "count", "expr": "len([1, 2, 3]) == 2"},
            {"name": "raises", "expr": "missing_name() == 1"},
            {"name": "passes", "expr": "1 == 1"}])
        self.assertEqual(rows[0], ["helpers", False, ""])
        self.assertEqual(rows[1], ["count", False, "got 3"])
        self.assertFalse(rows[2][1])
        self.assertIn("NameError", rows[2][2])
        self.assertEqual(rows[3], ["passes", True, ""])

    def _revolve_error(self, rings):
        """revolve_error() on rings given as (height, radius, x scale, x offset),
        48 points each, with float32 noise as Houdini stores them."""
        import numpy as np
        angle = np.arange(48) * 2 * np.pi / 48
        pts = np.concatenate([
            np.stack([radius * np.cos(angle) * sx + dx, np.full(48, y),
                      radius * np.sin(angle)], axis=1)
            for y, radius, sx, dx in rings]).astype(np.float32).astype(np.float64)
        saved = self.ns.get("used_points")
        self.ns["used_points"] = lambda: pts
        try:
            return self.ns["revolve_error"]()
        finally:
            self.ns["used_points"] = saved

    def test_two_rings_two_millimetres_apart_at_one_height_are_two_rings(self):
        # model_lathe_bottle-1 in out/evals/20261207-230126-sonnet: radii 0.0345
        # and 0.0365 at y 0.21, merged into one ring with a spread of 0.056.
        try:
            import numpy  # noqa: F401
        except ImportError:
            self.skipTest("numpy is not installed (Houdini has it)")
        self.assertLess(self._revolve_error([(0.21, 0.0345, 1, 0), (0.21, 0.0365, 1, 0)]), 1e-5)
        self.assertLess(self._revolve_error([(0.21, 0.0345, 1, 0), (0.21, 0.0347, 1, 0)]), 1e-5)
        self.assertLess(self._revolve_error([(0.21, 0.0345, 1, 0), (0.21, 0.0365, 1, 0),
                                             (0.3, 0.05, 1, 0)]), 1e-5)

    def test_a_squashed_or_off_centre_ring_is_reported(self):
        try:
            import numpy  # noqa: F401
        except ImportError:
            self.skipTest("numpy is not installed (Houdini has it)")
        squashed = self._revolve_error([(0.2, 0.05, 0.95, 0)])
        self.assertGreater(squashed, 0.045)
        self.assertGreater(self._revolve_error([(0.21, 0.0345, 1, 0), (0.21, 0.0365, 0.95, 0)]), 0.02)
        self.assertGreater(self._revolve_error([(0.2, 0.05, 1, 0.004)]), 0.05)

    def test_unmeasured_prims_is_documented(self):
        doc = self.ns["unmeasured_prims"].__doc__
        self.assertTrue(doc and chr(10) not in doc.strip())


if __name__ == "__main__":
    unittest.main()
