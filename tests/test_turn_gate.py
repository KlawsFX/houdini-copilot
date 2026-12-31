"""The Stop hook that makes a Build turn measure the model it built
(houdini_copilot/turn_gate.py).

Run:  python -m unittest tests.test_turn_gate
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())  # never the real one
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))

from houdini_copilot import policy, turn_gate  # noqa: E402

HINT = ("[playbooks] modeling-by-parts, modeling: read these with "
        "houdini_playbook before you plan or build.")


class Transcript:
    """Rows shaped like the CLI's own transcript (checked against a real one:
    a user message is a row of type user with a string; a tool result is a
    user row with a tool_result block; the Stop hook's note is a user row
    with isMeta set and the text `Stop hook feedback:`)."""

    def __init__(self):
        self.rows = []
        self.count = 0

    def user(self, text):
        self.rows.append({"type": "user", "message": {"role": "user", "content": text}})
        return self

    def call(self, name, given=None, ok=True, via=None):
        self.count += 1
        ident = f"toolu_{self.count}"
        server = "library" if name == "houdini_playbook" else "houdini"
        if via:
            full, given = (f"mcp__houdini__{via}",
                           {"name": f"mcp__houdini__{name}", "arguments": given or {}})
        else:
            full = f"mcp__{server}__{name}"
        self.rows.append({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": ident, "name": full, "input": given or {}}]}})
        self.rows.append({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": ident, "is_error": not ok,
             "content": [{"type": "text", "text": "{}"}]}]}})
        return self

    def calls(self, *names):
        for name in names:
            given = {"topic": name[len("playbook:"):]} if name.startswith("playbook:") else None
            self.call("houdini_playbook" if given else name, given)
        return self

    def feedback(self, text="x"):
        self.rows.append({"type": "user", "isMeta": True, "message": {
            "role": "user", "content": "Stop hook feedback:\n" + text}})
        return self

    def reply(self, text="done"):
        self.rows.append({"type": "assistant", "message": {"content": [
            {"type": "text", "text": text}]}})
        return self

    def reason(self):
        return turn_gate.reason(self.rows)


def run(prompt, *tools):
    return Transcript().user(prompt).calls(*tools)


class FailedRunsBlock(unittest.TestCase):
    def test_model_building_that_never_ran_check_model_is_blocked(self):
        # model_building, the failed run of 20261207-230126-sonnet.
        gate = run(HINT + "\nBuild a small house.", "playbook:modeling-architecture",
                   "build_network", "get_node_card", "build_network",
                   "capture_screenshot").reason()
        self.assertIn("`check_model` has not measured the model since", gate)
        self.assertIn("`build_network`", gate)
        self.assertNotIn("capture_screenshot", gate)

    def test_a_fan_converted_after_check_model_is_blocked(self):
        # model_by_parts_fan, the failed run: check_model, then execute_python.
        t = run("Model a desk fan.", "get_node_card", "get_node_card", "build_network",
                "execute_python", "check_model", "execute_python")
        gate = t.reason()
        self.assertIn("since `execute_python` changed the scene", gate)

    def test_a_parts_rig_that_never_ran_check_model_is_blocked(self):
        # model_parts_file_rig, both failed runs: playbooks modeling-by-parts
        # and modeling, parts tools through use_tool, no check_model.
        t = Transcript().user(HINT + "\nBuild the rig from parts.yaml.")
        t.calls("playbook:modeling-by-parts", "playbook:modeling")
        t.call("check_parts_spec", via="use_tool")
        t.call("build_part_standins", via="use_tool")
        t.calls("build_network", "build_network", "layout_children", "get_node_card")
        t.call("check_parts_assembly", via="use_read_tool")
        gate = t.reason()
        self.assertIn("`build_part_standins` and `build_network`", gate)
        self.assertNotIn("`check_parts_assembly` has not run", gate)

    def test_the_parts_check_is_named_when_it_is_stale_too(self):
        t = run(HINT + "\nBuild it.", "playbook:modeling-by-parts")
        t.call("check_parts_assembly", via="use_read_tool").calls("build_network")
        gate = t.reason()
        self.assertIn("`check_parts_assembly` has not run since `build_network`", gate)

    def test_a_tool_run_through_use_tool_counts_as_the_tool_it_carries(self):
        t = Transcript().user("Model a bolt.").calls("check_model")
        t.call("create_wrangle", via="use_tool")
        self.assertIn("`create_wrangle`", t.reason())


class ASetupIsSeenBeforeTheAnswer(unittest.TestCase):
    def built(self, options=None, effect="silk_drape"):
        t = Transcript().user("Drop a silk cloth over /obj/statue.")
        t.call("setup_effect", {}, via="use_tool")
        return t.call("setup_effect", {"effect": effect, "options": options or {}},
                      via="use_tool")

    def test_a_viewport_capture_is_not_a_look_at_the_shot(self):
        gate = self.built().calls("capture_screenshot").reason()
        self.assertIn("No rendered frame of `silk_drape`", gate)
        self.assertIn("start_job", gate)

    def test_a_render_that_was_opened_lets_it_finish(self):
        self.assertIsNone(self.built().calls("start_job", "wait_job", "look_at").reason())

    def test_a_setup_built_again_is_looked_at_again(self):
        t = self.built().calls("start_job", "wait_job", "look_at")
        t.call("setup_effect", {"effect": "silk_drape"}, via="use_tool")
        self.assertIn("silk_drape", t.reason())

    def test_no_render_is_asked_for_where_there_is_none(self):
        self.assertIsNone(self.built({"stage": False}).reason())
        self.assertIsNone(self.built(effect="shot_list").reason())
        self.assertIsNone(self.built().call("start_job", ok=False).reason())

    def test_a_later_message_is_not_held_for_it(self):
        t = self.built().calls("start_job", "wait_job", "look_at").reply()
        self.assertIsNone(t.user("Make it red.").calls("set_parameters").reason())


class PassedRunsDoNotBlock(unittest.TestCase):
    def test_a_build_followed_by_check_model_passes(self):
        self.assertIsNone(run(HINT + "\nBuild it.", "playbook:modeling-hard-surface",
                              "playbook:modeling-finish", "build_network",
                              "check_model").reason())

    def test_only_a_capture_after_the_last_check_model_passes(self):
        self.assertIsNone(run("Model a rock.", "playbook:modeling-organic",
                              "playbook:modeling-finish", "build_network",
                              "check_model",
                              "capture_screenshot", "get_node_card").reason())

    def test_a_layout_after_the_last_check_model_passes(self):
        self.assertIsNone(run("Model a rock.", "playbook:modeling-finish",
                              "build_network", "check_model", "layout_children", "set_node_color").reason())

    def test_an_ask_style_turn_with_only_reads_passes(self):
        self.assertIsNone(run("What is in my scene?", "get_scene_summary",
                              "get_node_info", "check_model").reason())

    def test_a_build_with_no_model_work_on_the_table_passes(self):
        # Wiring a small network: no playbook, no hint, no model tool.
        self.assertIsNone(run("Add a noise to the box.", "create_node",
                              "set_parameters", "verify_network").reason())

    def test_a_playbook_that_is_not_about_modeling_does_not_put_a_model_on_the_table(self):
        self.assertIsNone(run("[playbooks] terrain: read these.\nMake terrain.",
                              "playbook:terrain", "build_network").reason())

    def test_a_failed_change_is_not_a_change(self):
        t = Transcript().user(HINT + "\nBuild it.").calls("check_model")
        t.call("build_network", ok=False)
        self.assertIsNone(t.reason())

    def test_a_check_model_that_failed_has_not_measured(self):
        t = Transcript().user("Model it.").calls("build_network")
        t.call("check_model", ok=False)
        self.assertIn("`build_network`", t.reason())

    def test_an_earlier_turn_does_not_count(self):
        # The change was in the previous turn; this turn only reads.
        t = run("Model a rock.", "build_network", "check_model", "build_network")
        t.reply().user("What did you make?").calls("get_node_info")
        self.assertIsNone(t.reason())

    def chair(self):
        t = Transcript().user("Model a chair.")
        t.call("build_network", {"parent_path": "/obj/chair"})
        t.call("check_model", {"node_path": "/obj/chair/OUT"})
        return t.reply()

    def test_a_turn_that_only_adds_lights_after_a_model_is_not_blocked(self):
        t = self.chair().user("Add a three-point light rig.")
        t.call("create_node", {"parent_path": "/obj", "node_type": "hlight"})
        t.call("set_parameters", {"node_path": "/obj/key_light", "parms": {"tx": 2}})
        self.assertIsNone(t.reason())

    def test_a_later_turn_that_edits_the_measured_model_is_blocked(self):
        t = self.chair().user("Make the legs thicker.")
        t.call("set_parameters", {"node_path": "/obj/chair/legs", "parms": {"sx": 2}})
        self.assertIn("since `set_parameters` changed", t.reason())

    def test_one_object_is_not_another_with_the_same_start(self):
        t = self.chair().user("Dim the light.")
        t.call("set_parameter", {"node_path": "/obj/chair_light", "parm": "dimmer"})
        self.assertIsNone(t.reason())

    def test_a_modeling_hint_in_the_new_message_blocks_without_a_path(self):
        t = self.chair().user(HINT + "\nBuild a table.").calls("create_node")
        self.assertIn("`create_node`", t.reason())

    def test_a_script_that_names_the_path_in_its_code_counts(self):
        t = self.chair().user("Bevel it.")
        t.call("execute_python", {"code": "hou.node('/obj/chair/bevel1')"})
        self.assertIn("`execute_python`", t.reason())


class TheFinishingPlaybook(unittest.TestCase):
    def test_a_clean_check_model_without_modeling_finish_is_blocked(self):
        # model_hard_surface runs 1 and 3 of 20261208-011613-sonnet: only
        # modeling-hard-surface read, a clean check_model last, plate off y = 0.
        gate = run("[playbooks] modeling-hard-surface: read these.\nA plate.",
                   "playbook:modeling-hard-surface", "build_network",
                   "check_model").reason()
        self.assertIn("The `modeling-finish` playbook has not been read", gate)
        self.assertNotIn("has not measured", gate)
        self.assertEqual(gate.count("only then finish"), 1)

    def test_both_facts_come_in_one_reason_stale_one_first(self):
        gate = run("[playbooks] modeling-hard-surface: read these.\nA plate.",
                   "playbook:modeling-hard-surface", "build_network").reason()
        self.assertLess(gate.index("has not measured"), gate.index("modeling-finish"))
        self.assertEqual(gate.count("only then finish"), 1)

    def test_a_failed_read_does_not_count(self):
        t = run("Model a rock.", "build_network", "check_model")
        t.call("houdini_playbook", {"topic": "modeling-finish"}, ok=False)
        self.assertIn("modeling-finish", t.reason())

    def test_a_read_in_an_earlier_turn_counts(self):
        t = run("Model a rock.", "playbook:modeling-finish", "build_network",
                "check_model").reply()
        t.user("[playbooks] modeling: read these.\nAnother.").calls(
            "build_network", "check_model")
        self.assertIsNone(t.reason())

    def test_a_turn_that_changed_nothing_is_not_asked_to_read_it(self):
        self.assertIsNone(run("[playbooks] modeling-organic: read.\nLook.",
                              "get_scene_summary").reason())

    def test_the_earlier_turn_case_is_not_asked_to_read_it(self):
        t = Transcript().user("Model a chair.").calls("playbook:modeling-finish")
        t.call("check_model", {"node_path": "/obj/chair/OUT"}).reply()
        t.user("Dim.").call("set_parameter", {"node_path": "/obj/lamp/x"})
        self.assertIsNone(t.reason())
        u = Transcript().user("Model a chair.")
        u.call("check_model", {"node_path": "/obj/chair/OUT"}).reply()
        u.user("Thicker.").call("set_parameter", {"node_path": "/obj/chair/x"})
        self.assertNotIn("modeling-finish", u.reason())

    def test_two_blocks_is_still_the_limit(self):
        t = run("[playbooks] modeling-organic: read.\nA rock.", "build_network",
                "check_model").reply().feedback().reply().feedback()
        self.assertIsNone(t.reason())


class BlocksAreCounted(unittest.TestCase):
    def test_the_first_and_second_stop_of_a_turn_block(self):
        t = run(HINT + "\nBuild it.", "build_network")
        self.assertIsNotNone(t.reason())
        t.reply().feedback()
        self.assertIsNotNone(t.reason())

    def test_the_third_stop_of_a_turn_does_not_block(self):
        t = run(HINT + "\nBuild it.", "build_network").reply().feedback()
        t.calls("check_model", "set_parameter").reply().feedback()
        self.assertIsNone(t.reason())

    def test_a_new_message_starts_a_new_count(self):
        t = run("Build it.", "playbook:modeling-hard-surface", "build_network")
        t.reply().feedback().reply().feedback()
        self.assertIsNone(t.reason())
        t.user(HINT + "\nNow add a door.").calls("build_network")
        self.assertIsNotNone(t.reason())

    def test_a_feedback_row_is_not_a_user_message(self):
        t = run("Model it.", "build_network").reply().feedback()
        self.assertEqual(sum(turn_gate._real_user(r) for r in t.rows), 1)


class FailOpen(unittest.TestCase):
    def hook(self, text, transcript=None):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "t.jsonl"
            if transcript is not None:
                path.write_text(transcript, encoding="utf-8")
            data = json.dumps({"transcript_path": str(path)})
            out = io.StringIO()
            with mock.patch.object(sys, "stdin", io.StringIO(text or data)), \
                    mock.patch.object(sys, "stdout", out):
                code = turn_gate.main()
        return code, out.getvalue()

    def test_a_broken_transcript_lets_the_model_finish(self):
        for body in ("", "not json\n{\n", "[1, 2]\n", '{"type": "user"}\n'):
            self.assertEqual(self.hook(None, body), (0, ""), body)

    def test_a_missing_transcript_and_bad_input_let_the_model_finish(self):
        self.assertEqual(self.hook(None), (0, ""))
        self.assertEqual(self.hook("not json"), (0, ""))
        self.assertEqual(self.hook("{}"), (0, ""))

    def test_odd_rows_do_not_raise(self):
        rows = [{"type": "user", "message": {"content": None}},
                {"type": "assistant", "message": {"content": "text"}},
                {"type": "assistant", "message": {"content": [
                    {"type": "tool_use", "id": 1, "name": None, "input": "x"}]}},
                {"type": "user", "message": {"content": [{"type": "tool_result"}]}}]
        self.assertIsNone(turn_gate.reason(rows))

    def test_a_blocking_transcript_prints_the_decision(self):
        body = "\n".join(json.dumps(r) for r in
                         run(HINT + "\nBuild it.", "build_network").rows)
        code, out = self.hook(None, body)
        self.assertEqual(code, 0)
        decision = json.loads(out)
        self.assertEqual(decision["decision"], "block")
        self.assertIn("check_model", decision["reason"])

    def test_the_script_runs_on_its_own(self):
        done = subprocess.run([sys.executable, str(Path(turn_gate.__file__))],
                              input="{}", capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stdout), (0, ""))


class WhatChangesTheScene(unittest.TestCase):
    def test_the_rule_comes_from_the_policy_lists(self):
        for name in ("build_network", "execute_python", "set_parameter",
                     "build_part_standins", "create_wrangle"):
            self.assertTrue(turn_gate.changes_scene(name), name)
        for name in policy.READ_ONLY | policy.PROXIES | policy.FILE_OPS | {
                "houdini_playbook", "layout_children", "set_node_color"}:
            self.assertFalse(turn_gate.changes_scene(name), name)


if __name__ == "__main__":
    unittest.main()
