"""Auto: which Claude model a turn runs on (houdini_copilot/routing.py).

Run:  python -m unittest tests.test_routing
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())  # never the real one
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))

from houdini_copilot import playbooks, policy, routing, runner  # noqa: E402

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

    def test_every_family_offers_exact_versions(self):
        self.assertEqual(set(runner.VERSIONS), set(routing.MODELS))
        for family, versions in runner.VERSIONS.items():
            for label, exact in versions:
                self.assertTrue(exact.startswith(f"claude-{family}-"), exact)
                self.assertEqual(runner.clean_model(exact), exact)
                self.assertEqual(runner.model_label(exact), label)
        args = runner.build_args(
            ASK, Path("mcp.json"), "s", False, "claude-opus-5-6", "")
        self.assertEqual(args[args.index("--model") + 1], "claude-opus-5-6")

    def test_model_names(self):
        self.assertEqual(runner.model_label("opus"), "Opus")
        self.assertEqual(runner.model_label("claude-haiku-4-5-20251001"), "Haiku 4.5")
        self.assertEqual(runner.model_label("claude-opus-5-6[1m]"), "Opus 5.6")
        self.assertEqual(runner.model_label("claude-opus-9"), "claude-opus-9")
        self.assertEqual(runner.model_label(""), "")
        for bad in ("--dangerously-skip-permissions", "a b", "x&calc", "a\"b", None, ""):
            self.assertEqual(runner.clean_model(bad), "", bad)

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


def golden(task_id: str) -> dict:
    for path in sorted((ROOT / "tests" / "evals").glob("tasks*.json")):
        for task in json.loads(path.read_text(encoding="utf-8")):
            if task["id"] == task_id:
                return task
    raise KeyError(task_id)


class PublicHelpers(unittest.TestCase):
    def test_small_edit_and_judged_by_eye(self):
        self.assertTrue(routing.small_edit("Rename the node to OUT"))
        self.assertTrue(routing.small_edit("  make it red"))
        self.assertFalse(routing.small_edit("Build a pyro explosion"))
        self.assertTrue(routing.judged_by_eye("a photoreal forest road"))
        self.assertTrue(routing.judged_by_eye("A cinematic shot of a valley"))
        self.assertFalse(routing.judged_by_eye("Scatter 50 points on a grid"))


class PlaybookHints(unittest.TestCase):
    """The [playbooks] line a Build message gets (playbooks.hint_block)."""

    def topics(self, text, mode=BUILD, already=()):
        return playbooks.hint_block(mode, text, already)[1]

    def test_the_golden_tasks_that_skipped_their_playbook_get_it(self):
        # Both failed on a rule their playbook states, with playbooks: [].
        for task_id, slug in (("shot_set_dressing", "set-dressing"),
                              ("shot_camera_lens", "cinematography"),
                              ("model_fracture_ready", "modeling-fracture-ready")):
            task = golden(task_id)
            self.assertIn(slug, self.topics(task["prompt"], task["mode"]), task_id)

    def test_realistic_build_requests(self):
        cases = {
            "Create a pyro explosion with debris flying out of a crater": {"pyro", "rbd"},
            "Light the scene as a golden hour exterior with long shadows": {"lighting-scenes"},
            "Model a hero rock about 2 m across for a close-up": {"modeling-organic"},
            "Set up a vellum cloth sheet that drapes over a sphere": {"vellum"},
            "Export the animated character as an alembic cache to disk": {"export-import"},
        }
        for text, wanted in cases.items():
            self.assertTrue(wanted <= set(self.topics(text)), (text, self.topics(text)))

    def test_a_big_many_section_model_gets_the_parts_playbook(self):
        for text in ("Model a robot arm section by section, about 1.2 m long, with a base, "
                     "two links and a gripper",
                     "Model a locomotive in /obj, about 6 m long, with a boiler, a cab "
                     "and six wheels"):
            self.assertIn("modeling-by-parts", self.topics(text), text)

    def test_a_many_piece_prop_gets_the_base_modeling_playbook_not_the_parts_one(self):
        topics = self.topics("Build a desk lamp as a model with a base, an arm and a "
                             "shade, about 0.5 m tall")
        self.assertIn("modeling", topics)
        self.assertNotIn("modeling-by-parts", topics)

    def test_the_old_eval_words_alone_do_not_send_a_prop_to_the_parts_file(self):
        topics = self.topics("Build a desk fan in /obj as one model: a round base, a "
                             "column and a motor housing, about 0.35 m wide")
        self.assertNotIn("modeling-by-parts", topics)
        self.assertIn("modeling", topics)

    def test_a_request_with_a_modeling_kind_does_not_also_get_the_base_one(self):
        topics = self.topics("Model a steel bracket with two bolt holes, about 0.1 m wide")
        self.assertEqual(topics[0], "modeling-hard-surface")
        self.assertNotIn("modeling", topics)

    def test_a_build_that_is_not_a_model_does_not_get_the_base_modeling_playbook(self):
        self.assertNotIn("modeling", self.topics(
            "Create a pyro explosion with debris flying out of a crater"))

    def test_plain_misses_from_review(self):
        cases = {
            "Set up a waterfall hitting rocks with mist": ["flip"],
            "Simulate a flag waving in strong wind on a pole": ["vellum"],
            "Give the rock a mossy wet material and render a turntable":
                ["materials", "rendering-karma"],
        }
        for text, wanted in cases.items():
            self.assertEqual(self.topics(text), wanted, text)
        # There is no crowd playbook: nothing is better than a wrong one.
        self.assertEqual(self.topics("Build a crowd of people walking through a city street"),
                         [])

    def test_a_polite_request_is_not_a_question(self):
        self.assertEqual(
            self.topics("Can you create a realistic explosion with fire and smoke in the forest"),
            ["pyro", "layering-fx", "set-dressing"])
        self.assertEqual(self.topics("Could you please build me a forest floor with "
                                     "scattered rocks, ferns and fallen trees"),
                         ["set-dressing"])
        self.assertEqual(self.topics("Would you set up a realistic rain storm over a city "
                                     "at night?"), ["set-dressing", "lighting-scenes"])
        for question in ("Can a pyro sim run on the GPU?", "Why is my pyro sim slow?",
                         "Can you tell me why my pyro sim is slow?"):
            self.assertEqual(self.topics(question), [], question)

    def test_a_shot_gets_the_shot_playbooks(self):
        # Most specific first: the request's own topics, then cinematography
        # (it asks for a shot or camera), its subject, then lighting-scenes.
        cases = {
            "Create a muddy road through a pine forest after rain, photoreal":
                ["set-dressing", "lighting-scenes"],
            "I want a cinematic shot of a mountain valley at golden hour with fog":
                ["terrain", "lighting-scenes", "cinematography"],
            "Make a photoreal campfire at night with embers and smoke drifting up":
                ["layering-fx", "pyro", "lighting-scenes"],
            "Create a cinematic slow-motion car crash with flying glass and debris":
                ["rbd", "cinematography", "layering-fx"],
            "Animate a realistic walk cycle for a character crossing a street, "
            "with a cinematic camera": ["animation", "cinematography", "set-dressing"],
            "Render a photoreal product shot of a perfume bottle with soft studio lighting":
                ["lighting-scenes", "cinematography"],
            "Build a realistic ocean shoreline with waves crashing on rocks at sunset":
                ["lighting-scenes", "flip", "layering-fx"],
            "Make an abandoned city street look real after an earthquake, with rubble "
            "and dust": ["layering-fx", "set-dressing", "lighting-scenes"],
        }
        for text, wanted in cases.items():
            self.assertEqual(self.topics(text), wanted, text)
        # A model is not a shot: "hero" and "close-up" do not add shot playbooks.
        self.assertEqual(self.topics("Can you model a hero rock about 2 m across for a "
                                     "close-up?"), ["modeling-organic"])

    def test_no_hint_for_small_requests_questions_or_other_modes(self):
        for text in ("make a box", "Make a box", "Rename the pyro solver to OUT_smoke please",
                     "Set the voxel size of the smoke to 0.05 on pyrosolver1",
                     "Why does my wrangle give a VEX error about an undeclared variable?",
                     "How do I scatter rocks on the terrain with a mask",
                     "Flip the normals on this mesh and fuse the points please"):
            self.assertEqual(self.topics(text), [], text)
        question = "How do I write a VEX wrangle that finds the nearest points?"
        self.assertEqual(self.topics(question, ASK), [])
        self.assertEqual(self.topics(question, TEACH), [])
        self.assertEqual(self.topics(golden("ask_explains_error")["prompt"], ASK), [])
        self.assertEqual(playbooks.hint_block(ASK, golden("shot_set_dressing")["prompt"]),
                         ("", []))

    def test_words_that_only_look_like_a_topic_do_not_count(self):
        # A node path is a name; "flipped" is not FLIP; "do not fracture"
        # is not a fracture; a rock to scatter is not a rock to model.
        self.assertNotIn("terrain", self.topics(golden("color_by_height")["prompt"]))
        self.assertNotIn("flip", self.topics(golden("texture_crate")["prompt"]))
        self.assertNotIn("rbd", self.topics(golden("model_fracture_ready")["prompt"]))
        self.assertNotIn("modeling-organic", self.topics(golden("shot_set_dressing")["prompt"]))
        # "water" and "flip" count only in their fluid sense; a display flag is
        # not a cloth flag.
        self.assertEqual(self.topics("Model a water bottle with a screw cap, ready to texture"),
                         ["modeling-curves", "modeling-finish"])
        self.assertNotIn("vellum", self.topics(golden("solaris_lights")["prompt"]))
        self.assertIn("flip", self.topics("Build a FLIP tank where a cube drops into the pool"))

    def test_at_most_three_and_none_twice_in_a_conversation(self):
        text = ("Build a FLIP water splash, a pyro fire, a vellum cloth, an rbd shatter "
                "and a particle emitter")
        self.assertEqual(len(self.topics(text)), playbooks.HINT_LIMIT)
        first = self.topics(golden("shot_set_dressing")["prompt"])
        self.assertEqual(self.topics(golden("shot_set_dressing")["prompt"], already=first), [])

    def test_plain_words_find_the_ready_made_setup(self):
        for text, setup in (
                ("Make a polished gold title that says NOVA, on a dark floor", "metal_title"),
                ("Make a transition where a.png turns into b.png block by block", "block_flip"),
                ("Make a.png blow away like fine dust, and b.png form out of it",
                 "dust_transition"),
                ("Turn /obj/ball into glass, make it burst and come back", "glass_burst"),
                ("Drop a blue silk cloth over /obj/statue and let it settle", "silk_drape"),
                ("I need water splashing onto /obj/broken_floor", "water_floor"),
                ("Make a small fire that gets put out by water", "fire_quench"),
                ("Add blue streaks of light flowing around /obj/figure", "light_trails"),
                ("Add a shockwave and heat haze to these frames", "shockwave_haze"),
                ("Finish these frames like a film: soft glow, light grain", "finish"),
                ("How bright is the light at 0, 1, 0 in my scene?", "measure_light"),
                ("These rendered frames flicker. Calm them down", "steady"),
                ("Set up a shot list for my film and lock the fire", "shot_list"),
                ("Join these frames into one film for LinkedIn with music", "assemble")):
            line, named = playbooks.hint_block(BUILD, text)
            self.assertIn(f"setup:{setup}", named, text)
            self.assertTrue(line.startswith("[setups]"), line)
            # Asked again in the same chat, it is about the one already there.
            self.assertNotIn(f"setup:{setup}", playbooks.hint_block(BUILD, text, named)[1])

    def test_other_requests_are_not_sent_to_a_setup(self):
        for path in sorted((ROOT / "tests" / "evals").glob("tasks*.json")):
            for task in json.loads(path.read_text(encoding="utf-8")):
                self.assertEqual(playbooks.suggest_setups(task.get("prompt", "")), [],
                                 task["id"])
        for text in ("Model a glass bottle", "Make a pyro fire on a wood pile",
                     "Build a title block for the drawing", "Light the hall like the photo",
                     "Drop rocks on the floor", "Set the frame range to 1 to 240"):
            self.assertEqual(playbooks.suggest_setups(text), [], text)

    def test_the_line_and_its_meaning(self):
        line, topics = playbooks.hint_block(BUILD, golden("shot_camera_lens")["prompt"])
        self.assertTrue(line.startswith("[playbooks] cinematography"))
        self.assertEqual(line.count("\n"), 0)
        self.assertLess(len(line), 200)
        self.assertIn("[playbooks]", policy.PLAYBOOK_PROMPT)
        installed = {book["slug"] for book in playbooks.all_playbooks()}
        self.assertLessEqual(set(playbooks._TRIGGERS), installed)


if __name__ == "__main__":
    unittest.main()
