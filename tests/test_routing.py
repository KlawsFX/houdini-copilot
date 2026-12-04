"""Auto: which Claude model a turn runs on (houdini_copilot/routing.py).

Run:  python -m unittest tests.test_routing
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))

from houdini_copilot import policy, routing, runner  # noqa: E402

ASK, TEACH, BUILD = policy.ASK, policy.TEACH, policy.BUILD
LIGHT, STANDARD, HEAVY, TOP = routing.LIGHT, routing.STANDARD, routing.HEAVY, routing.TOP


def tier(mode, text, **more):
    return routing.classify(mode, text, **more)[0]


class Classify(unittest.TestCase):
    def test_a_quick_question_is_light(self):
        for text in ("What does the Geometry Spreadsheet show?",
                     "Where is the bevel node?", "Delete /obj/keep for me."):
            self.assertEqual(tier(ASK, text), LIGHT, text)
        self.assertEqual(tier(TEACH, "What is a point attribute?"), LIGHT)

    def test_a_how_or_why_question_is_standard(self):
        self.assertEqual(tier(ASK, "Why is /obj/broken/lift failing?"), STANDARD)
        self.assertEqual(tier(TEACH, "Can you check my network?"), STANDARD)
        self.assertEqual(tier(ASK, "What is in this picture?", images=1), STANDARD)

    def test_a_long_question_to_work_through_is_heavy(self):
        text = "Review my whole destruction pipeline and compare " + "the options " * 30
        self.assertEqual(tier(ASK, text), HEAVY)

    def test_asking_never_reaches_the_top_model(self):
        text = "Why does my cinematic photoreal explosion shot look wrong? " * 20
        self.assertLess(tier(ASK, text, images=2), TOP)

    def test_short_work_that_leaves_nothing_to_decide_is_light(self):
        for text in (
                "Scatter exactly 50 points on a 10 by 10 grid and copy a 0.2 box onto each.",
                "Rename box1 to crate.", "Make it 2 units taller.",
                "Set the box size to 2 by 3 by 4."):
            self.assertEqual(tier(BUILD, text), LIGHT, text)
        # Making something new without its numbers is not a small change.
        for text in ("Create a table.", "Make 3 variations of the selected setup.",
                     "Add a wrangle that colours the points by height."):
            self.assertEqual(tier(BUILD, text), STANDARD, text)

    def test_spelled_out_work_is_standard_in_any_area(self):
        for text in (
                "Make a small digital asset named crate_tool with a size of 1 by 2 by 3.",
                "In /stage add Karma render settings at 1280 by 720 with 64 samples.",
                "Tiny FLIP fluid simulation: a 0.6 unit cube of water at y = 2 in a "
                "2 by 2 by 2 tank, particle separation 0.05.",
                "Build a KineFX chain of 5 joints, 1 unit apart."):
            self.assertEqual(tier(BUILD, text), STANDARD, text)

    def test_open_work_is_heavy(self):
        for text in ("Make an explosion.",
                     "Model a three-storey town house about 8 m wide with a pitched roof.",
                     "Make the lighting more realistic.",
                     "Build me a spaceship."):
            self.assertEqual(tier(BUILD, text), HEAVY, text)

    def test_a_finished_result_is_top(self):
        for text in ("Model a hero rock about 2 m across. It is for a close-up.",
                     "A cinematic explosion shot with a building collapsing."):
            self.assertEqual(tier(BUILD, text), TOP, text)
        self.assertEqual(tier(BUILD, "Build this house.", images=1), TOP)

    def test_asking_for_less_gets_less(self):
        self.assertEqual(tier(BUILD, "A simple smoke simulation to test the collider."),
                         STANDARD)
        self.assertEqual(tier(BUILD, "Block out a house, a rough stand-in."), STANDARD)

    def test_every_request_gets_a_reason(self):
        for mode in (ASK, TEACH, BUILD):
            for text in ("", "hi", "Make a photoreal ocean shot"):
                level, why = routing.classify(mode, text)
                self.assertIn(level, (LIGHT, STANDARD, HEAVY, TOP))
                self.assertTrue(why)


class Pick(unittest.TestCase):
    def state(self, level, ago=10.0, failed=False):
        return {"tier": level, "at": 1000.0 - ago, "failed": failed}

    def pick(self, mode, text, state=None, **more):
        return routing.pick(mode, text, state=state, live=state is not None,
                            now=1000.0, **more)

    def test_a_first_message_gets_what_it_needs(self):
        choice = self.pick(BUILD, "Build a KineFX chain of 5 joints, 1 unit apart.")
        self.assertEqual((choice.model, choice.label), ("sonnet", "Sonnet"))
        self.assertEqual(self.pick(BUILD, "Rename box1 to crate.").model, "haiku")
        self.assertEqual(self.pick(ASK, "Where is the bevel node?").model, "haiku")
        self.assertEqual(self.pick(BUILD, "Make an explosion.").model, "opus")

    def test_the_same_request_always_gets_the_same_model(self):
        self.assertEqual(self.pick(BUILD, "Make an explosion."),
                         self.pick(BUILD, "Make an explosion."))

    def test_a_small_follow_up_stays_on_the_warm_model(self):
        choice = self.pick(BUILD, "Add a wrangle that colours it by height.", self.state(HEAVY))
        self.assertEqual(choice.tier, HEAVY)
        self.assertIn("cache", choice.reason)

    def test_a_small_follow_up_drops_once_the_cache_is_cold(self):
        cold = self.state(HEAVY, ago=routing.CACHE_SECONDS + 60)
        text = "Add a wrangle that colours it by height."
        self.assertEqual(self.pick(BUILD, text, cold).tier, STANDARD)
        # Billed per use, the cache lasts minutes, not an hour.
        soon = self.state(HEAVY, ago=routing.CACHE_SECONDS_API + 60)
        self.assertEqual(self.pick(BUILD, text, soon).tier, HEAVY)
        self.assertEqual(self.pick(BUILD, text, soon, api_key=True).tier, STANDARD)

    def test_a_quick_question_or_small_change_drops_to_the_light_model_at_once(self):
        choice = self.pick(ASK, "Where is the bevel node?", self.state(TOP))
        self.assertEqual(choice.tier, LIGHT)
        self.assertEqual(self.pick(BUILD, "Make it 2 units taller.", self.state(TOP)).tier,
                         LIGHT)

    def test_a_bigger_request_moves_up(self):
        choice = self.pick(BUILD, "Now make a cinematic explosion shot.", self.state(STANDARD))
        self.assertEqual(choice.tier, TOP)

    def test_a_failed_turn_or_a_complaint_moves_up_one(self):
        failed = self.state(STANDARD, failed=True)
        self.assertEqual(self.pick(BUILD, "Rename box1 to crate.", failed).tier, HEAVY)
        light = self.state(LIGHT, failed=True)
        self.assertEqual(self.pick(BUILD, "Rename box1 to crate.", light).tier, STANDARD)
        self.assertEqual(
            self.pick(BUILD, "That's wrong, still not working.", self.state(STANDARD)).tier,
            HEAVY)
        self.assertEqual(
            self.pick(BUILD, "still broken", self.state(TOP, failed=True)).tier, TOP)

    def test_a_ceiling_holds(self):
        choice = self.pick(BUILD, "A cinematic explosion shot.", ceiling=HEAVY)
        self.assertEqual(choice.model, "opus")

    def test_a_new_conversation_forgets_the_last_one(self):
        choice = routing.pick(BUILD, "Rename box1 to crate.",
                              state=self.state(TOP, failed=True), live=False)
        self.assertEqual(choice.tier, LIGHT)


class Unavailable(unittest.TestCase):
    def test_a_model_the_account_lacks_is_told_from_a_failed_turn(self):
        for text in ("The model claude-fable-5-2 is not available on your plan.",
                     "Invalid model name: fable",
                     'API Error: 404 {"type":"not_found_error","message":"model: x"}',
                     "You do not have access to this model.",
                     "model: fable does not exist or you do not have access to it"):
            self.assertTrue(routing.unavailable(text), text)
        for text in ("", "The assistant stopped with an error.",
                     "Houdini is not attached.", "Rate limit reached, try again later.",
                     "The model check found 3 open edges."):
            self.assertFalse(routing.unavailable(text), text)


class After(unittest.TestCase):
    def test_what_a_turn_leaves_behind(self):
        choice = routing.Choice(STANDARD, "sonnet", "x")
        self.assertEqual(routing.after(choice, True, now=5.0),
                         {"tier": STANDARD, "at": 5.0, "failed": False})
        self.assertTrue(routing.after(choice, False)["failed"])
        self.assertTrue(routing.after(choice, True, tool_errors=4)["failed"])
        self.assertFalse(routing.after(choice, True, tool_errors=2)["failed"])
        self.assertTrue(routing.after(choice, True, reverted=True)["failed"])
        json.dumps(routing.after(choice, True))      # saved with the chat


class Wiring(unittest.TestCase):
    def test_auto_is_offered_first_and_is_never_sent_as_a_model(self):
        self.assertEqual(runner.MODELS[0], ("Auto", routing.AUTO))
        for label, value in runner.MODELS:
            if value and value != routing.AUTO:
                self.assertIn(value, routing.MODELS, label)
        args = runner.build_args(ASK, Path("mcp.json"), "s", False, routing.AUTO, "")
        self.assertNotIn("--model", args)
        args = runner.build_args(ASK, Path("mcp.json"), "s", False, "haiku", "")
        self.assertEqual(args[args.index("--model") + 1], "haiku")

    def test_the_golden_tasks_spread_over_the_tiers(self):
        tasks = []
        for path in sorted((ROOT / "tests" / "evals").glob("tasks*.json")):
            tasks += json.loads(path.read_text(encoding="utf-8"))
        picks = {t["id"]: routing.pick(t["mode"], t["prompt"]).tier for t in tasks}
        # Spelled-out work the standard model passes stays on it.
        for name in ("karma_render_settings", "hda_crate", "sim_flip_drop",
                     "kinefx_chain", "fix_vex_error"):
            self.assertEqual(picks[name], STANDARD, name)
        # Short, fully specified work the light model passes goes to it.
        for name in ("copy_boxes", "staircase", "export_usd", "cop_checker"):
            self.assertEqual(picks[name], LIGHT, name)
        # Work judged by eye, which the standard model misses, moves up.
        for name in ("shot_golden_hour", "shot_layered_fx", "model_building"):
            self.assertGreaterEqual(picks[name], HEAVY, name)
        self.assertEqual(picks["teach_lookup_direct"], LIGHT)
        share = sum(1 for level in picks.values() if level <= STANDARD) / len(picks)
        self.assertGreater(share, 0.6)     # most requests never reach a big model


if __name__ == "__main__":
    unittest.main()
