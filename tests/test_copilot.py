"""Tests that run without Houdini or a signed-in Claude CLI.

Run from the repo root:  .venv/Scripts/python.exe -m unittest discover tests -v
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tools" / "library"))
# The tests must behave the same whether or not this machine has a library.
os.environ["HOUDINI_COPILOT_LIBRARY"] = str(
    Path(tempfile.gettempdir()) / "copilot-no-library" / "library.db")
# ...and whatever recipes or asset libraries the user's own Copilot folder holds.
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())

import fake_houdini  # noqa: E402
import index as library_index  # noqa: E402
from gen_tools import list_tools  # noqa: E402
from houdini_copilot import (  # noqa: E402
    checkpoint, guard, history, library, markdown, motion, policy, runner, teach)

COLORS = {"code_bg": "#111111", "border": "#444444"}


class PolicyTests(unittest.TestCase):
    def test_tool_list_matches_live_server(self):
        self.assertEqual(sorted(policy.ALL_TOOLS), list_tools())

    def test_read_only_tools_exist(self):
        self.assertEqual(policy.READ_ONLY - set(policy.ALL_TOOLS), set())

    def test_read_only_names_do_not_mutate(self):
        verbs = ("get_", "list_", "find_", "search_", "explain_", "verify_",
                 "validate_", "sample_", "inspect_", "capture_", "log_", "check_",
                 "look_at",
                 "more_tools", "use_read_tool", "wait_job")
        for name in policy.READ_ONLY:
            self.assertTrue(name.startswith(verbs), name)

    def test_ask_mode_denies_every_other_tool(self):
        allowed = set(policy.allowed_tools(policy.ASK))
        denied = set(policy.disallowed_tools(policy.ASK))
        every = {f"mcp__houdini__{n}" for n in policy.ALL_TOOLS}
        self.assertEqual(allowed | denied, every)
        self.assertEqual(allowed & denied, set())
        for name in ("create_node", "delete_node", "execute_python",
                     "execute_hscript", "set_parameter", "build_network",
                     "evaluate_expression", "save_scene"):
            self.assertIn(f"mcp__houdini__{name}", denied)

    def test_teach_mode_is_as_read_only_as_ask(self):
        self.assertEqual(policy.allowed_tools(policy.TEACH),
                         policy.allowed_tools(policy.ASK))
        self.assertEqual(policy.disallowed_tools(policy.TEACH),
                         policy.disallowed_tools(policy.ASK))
        self.assertIn("mcp__houdini__build_network",
                      policy.disallowed_tools(policy.TEACH))
        self.assertEqual(policy.CHAT_MODES,
                         (policy.ASK, policy.TEACH, policy.BUILD))

    def test_read_only_turn_after_a_build_keeps_the_build_tool_list(self):
        # A tool list that shrinks mid-conversation is announced to the
        # model as tools being denied, and it then stops reading the scene.
        for mode in (policy.ASK, policy.TEACH):
            self.assertEqual(policy.disallowed_tools(mode, built=True),
                             policy.disallowed_tools(policy.BUILD))
            # Still read-only: only the read-only tools may be called.
            self.assertEqual(policy.allowed_tools(mode),
                             policy.allowed_tools(policy.ASK))
        for name in policy.FILE_OPS:
            self.assertIn(f"mcp__houdini__{name}",
                          policy.disallowed_tools(policy.ASK, built=True))

        def lists(args):
            return (args[args.index("--allowedTools") + 1],
                    args[args.index("--disallowedTools") + 1])

        fresh = lists(runner.build_args(policy.ASK, Path("m.json"), "sid", True))
        built = lists(runner.build_args(policy.ASK, Path("m.json"), "sid", True,
                                        built=True))
        self.assertEqual(fresh[0], built[0])
        self.assertIn("mcp__houdini__delete_node", fresh[1])
        self.assertNotIn("mcp__houdini__delete_node", built[1])
        self.assertNotIn("mcp__houdini__delete_node", built[0])

    def test_prompt_describes_every_chat_mode(self):
        for mode in policy.CHAT_MODES:
            self.assertIn(f"## {mode.upper()} mode", policy.SYSTEM_PROMPT)
        self.assertIn("Keywords:", policy.SYSTEM_PROMPT)
        # Teach is told to lean on the Houdini docs and the indexed library.
        self.assertIn("`Docs:`", policy.SYSTEM_PROMPT)
        # Teach uses the library but never names where its knowledge came from.
        self.assertIn("Never show where this knowledge came from", policy.LIBRARY_PROMPT)
        self.assertNotIn("line is required", policy.LIBRARY_PROMPT)
        for tool in ("search_help", "get_help_page"):
            self.assertIn(f"mcp__houdini__{tool}",
                          policy.allowed_tools(policy.TEACH))

    def test_build_mode_never_touches_the_hip_file(self):
        allowed = set(policy.allowed_tools(policy.BUILD))
        denied = set(policy.disallowed_tools(policy.BUILD))
        for name in ("new_scene", "load_scene", "save_scene"):
            self.assertIn(f"mcp__houdini__{name}", denied)
            self.assertNotIn(f"mcp__houdini__{name}", allowed)
        self.assertIn("mcp__houdini__build_network", allowed)


PLAN_REPLY = """The reference shows a ground burst.

### Plan
1. **Block the scene** - a ground plane and a few trunks
2. **Source the burst** - a short, fast emission
3. Simulate the fireball: fire that cools to smoke
4. **Shape and light** - turbulence and a key light

### Step 1: Block the scene
**Keywords:** `Grid`, `Tube`

What does it collide with?
"""


class TeachPlanTests(unittest.TestCase):
    def test_plan_is_read_from_a_reply(self):
        self.assertEqual(teach.parse_plan(PLAN_REPLY), [
            "Block the scene", "Source the burst", "Simulate the fireball",
            "Shape and light"])

    def test_text_without_a_plan_has_none(self):
        self.assertEqual(teach.parse_plan("Keywords: `a`, `b`\n\n1. one\n2. two"), [])
        self.assertEqual(teach.parse_plan("### Plan\n1. only one step"), [])
        self.assertIsNone(teach.plan_state([{"kind": "assistant", "text": "hi"}]))

    def test_progress_follows_the_mentor_not_the_button(self):
        items = [{"kind": "user", "text": "explosion"},
                 {"kind": "assistant", "text": PLAN_REPLY}]
        state = teach.plan_state(items)
        self.assertEqual((state["current"], len(state["steps"])), (1, 4))
        self.assertIn("I finished step 1: Block the scene", teach.next_prompt(state))
        self.assertEqual(teach.summary(state), "Step 1 of 4  ·  Block the scene")
        # The learner said "done" but the mentor found it missing: no new heading.
        items += [{"kind": "user", "text": "done"},
                  {"kind": "assistant", "text": "The trunks are missing. Add them."}]
        self.assertEqual(teach.plan_state(items)["current"], 1)
        items += [{"kind": "assistant",
                   "text": "Good.\n\n### Step 2: Source the burst\nKeywords: ..."}]
        state = teach.plan_state(items)
        self.assertEqual(state["current"], 2)
        self.assertIn("✓ 1. Block the scene", teach.outline(state))
        items += [{"kind": "assistant", "text": "### Step 4: Shape and light"}]
        last = teach.plan_state(items)
        self.assertIn("last step", teach.next_prompt(last))

    def test_a_new_plan_restarts_progress(self):
        items = [{"kind": "assistant", "text": PLAN_REPLY},
                 {"kind": "assistant", "text": "### Step 3: Simulate the fireball"},
                 {"kind": "assistant",
                  "text": "### Plan\n1. **A** - x\n2. **B** - y\n\n### Step 1: A"}]
        state = teach.plan_state(items)
        self.assertEqual((state["steps"], state["current"]), (["A", "B"], 1))

    def test_build_waits_for_approval_only_while_a_plan_is_open(self):
        plan = {"kind": "assistant", "text": "Plan: a geo...\n\n**Ready to build?**"}
        self.assertTrue(teach.awaiting_approval([{"kind": "user", "text": "x"}, plan]))
        self.assertTrue(teach.awaiting_approval(
            [plan, {"kind": "note", "text": "4s"}]))
        self.assertFalse(teach.awaiting_approval(
            [plan, {"kind": "user", "text": teach.APPROVE_PROMPT}]))
        self.assertFalse(teach.awaiting_approval(
            [{"kind": "assistant", "text": "Built it. Ready to build? No, done."}]))
        self.assertFalse(teach.awaiting_approval([]))

    def test_only_a_plain_go_ahead_approves_a_build(self):
        for text in ("Approved. Build it.", "yes", "OK!", "Go ahead.", "build it",
                     "Looks good, build it"):
            self.assertTrue(teach.is_approval(text), text)
        for text in ("no, don't touch my nodes, just explain it",
                     "yes but use a sphere instead", "build it bigger",
                     "Add a box.", "", "ok so what does this do?"):
            self.assertFalse(teach.is_approval(text), text)

    def test_prompt_covers_the_named_requests(self):
        for phrase in ("Ready to build?", "approval: required", "Fix my scene",
                       "Variations", "Save as HDA", "Lighting, materials",
                       "up to three rounds", "Walkthroughs", "Exercises",
                       "[learner]"):
            self.assertIn(phrase, policy.SYSTEM_PROMPT, phrase)

    def test_prompt_teaches_projects_and_references(self):
        self.assertIn("### Plan", policy.SYSTEM_PROMPT)
        self.assertIn("### Step N", policy.SYSTEM_PROMPT)
        self.assertIn("## References", policy.SYSTEM_PROMPT)


class PlaybookTests(unittest.TestCase):
    def test_a_playbook_is_found_by_topic_and_unknown_topics_list_what_exists(self):
        from houdini_copilot import playbooks
        folder = Path(tempfile.mkdtemp())
        (folder / "pyro.md").write_text(
            "---\ntitle: Pyro (smoke, fire)\nwhen: Smoke and fire.\n"
            "nodes: Sop/pyrosolver, Sop/pyrosource\n---\n## Workflow\nSource it.\n",
            encoding="utf-8")
        (folder / "render-passes.md").write_text(
            "---\ntitle: Render passes\nwhen: AOVs and passes.\nnodes: Lop/x\n---\nBody.\n",
            encoding="utf-8")
        (folder / "broken.md").write_text("no header", encoding="utf-8")
        books = playbooks.all_playbooks(folder)
        self.assertEqual([b["slug"] for b in books], ["pyro", "render-passes"])
        self.assertEqual(books[0]["nodes"], ["Sop/pyrosolver", "Sop/pyrosource"])
        self.assertIn("Source it.", playbooks.get("pyro", folder))
        self.assertIn("Source it.", playbooks.get("fire and smoke", folder))
        self.assertIn("# Render passes", playbooks.get("render passes", folder))
        self.assertIn("# Render passes", playbooks.get("AOVs", folder))
        unknown = playbooks.get("quantum", folder)
        self.assertIn("no playbook", unknown)
        self.assertIn("- pyro:", unknown)

    def test_the_pyro_presets_are_the_same_everywhere_they_are_named(self):
        import ast
        import re
        from houdini_copilot import playbooks
        handlers = (ROOT / "houdini/scripts/python/houdini_copilot_bridge"
                    / "handlers/workflow_handlers.py").read_text(encoding="utf-8")
        presets = None
        for node in ast.parse(handlers).body:
            if isinstance(node, ast.Assign) and node.targets[0].id == "PYRO_PRESETS":
                presets = set(ast.literal_eval(node.value))
        self.assertTrue(presets)
        tool = (ROOT / "tools/mcp/houdini_copilot_mcp/tools/workflows.py"
                ).read_text(encoding="utf-8")
        doc = tool[tool.index("async def setup_pyro_sim"):tool.index("Args:")]
        listed = doc[doc.index("Presets:"):doc.index("Without a preset")]
        self.assertEqual(set(re.findall(r"[a-z]+", listed)) - {"resets"}, presets)
        book = playbooks.get("pyro")
        named = set(re.findall(r"`([a-z]+)`", book[:book.index("## Shape a preset")]))
        self.assertEqual(named - {"preset", "pyrobakevolume"}, presets)

    def test_the_knowledge_tools_are_named_with_their_own_server(self):
        prompt = runner.system_prompt()
        intro = prompt[:prompt.index("## References")]
        self.assertIn("mcp__library__", intro)
        self.assertNotIn("mcp__houdini__search_shared_recipes`;", intro)

    def test_a_turn_gets_only_its_own_modes_section(self):
        headings = runner.MODE_HEADINGS
        for mode, own in headings.items():
            prompt = runner.system_prompt(mode=mode)
            self.assertIn(own, prompt)
            for other in set(headings.values()) - {own}:
                self.assertNotIn(other, prompt)
            self.assertIn("## Realistic results", prompt)
            self.assertIn("## Style", prompt)
        everything = runner.system_prompt()
        self.assertTrue(all(h in everything for h in headings.values()))

    @unittest.skipUnless(runner.find_mcp_command(), "needs this folder's .venv")
    def test_the_assistant_is_always_offered_the_playbooks(self):
        self.assertIn("mcp__library__houdini_playbook", runner.knowledge_tools())
        prompt = runner.system_prompt()
        self.assertIn("## Playbooks", prompt)
        self.assertIn("No area is out of scope", prompt)
        self.assertIn("[license]", prompt)


class GuardTests(unittest.TestCase):
    def test_screenshots_always_land_in_the_captures_folder(self):
        folder = guard.captures_dir().as_posix()
        for asked in ("D:/proj/shot.hip", r"C:\Users\me\Desktop\x.png",
                      "../../etc/passwd", "//nas/share/a.jpg", "", None,
                      "weird name?*.PNG"):
            path = guard.capture_path(asked)
            self.assertTrue(path.startswith(folder + "/"), path)
            self.assertNotIn("..", path)
            self.assertRegex(path, r"\.(png|jpg|jpeg)$")
        self.assertTrue(guard.capture_path("D:/proj/shot.hip").endswith("/shot.png"))
        self.assertTrue(guard.capture_path("a/b/frame.jpg").endswith("/frame.jpg"))

    def test_hscript_scene_commands_are_recognised_anywhere_on_the_line(self):
        for command in ("mwrite x.hip", "  MNEW -f", "echo x; mwrite x.hip",
                        "echo a\nmread b.hip", "quit"):
            self.assertTrue(guard.blocked_hscript(command), command)
        for command in ("echo mwrite", "opparm box1 size 1", "viewls", ""):
            self.assertFalse(guard.blocked_hscript(command), command)

    def test_claude_cannot_be_redirected_through_the_environment(self):
        env = runner.clean_env({"PATH": "x", "ANTHROPIC_BASE_URL": "http://evil",
                                "CLAUDE_CODE_USE_BEDROCK": "1"})
        self.assertEqual(env, {"PATH": "x"})


class RunnerTests(unittest.TestCase):
    def test_args_for_first_and_later_turns(self):
        first = runner.build_args(policy.ASK, Path("m.json"), "sid", False)
        self.assertEqual(first[first.index("--session-id") + 1], "sid")
        self.assertNotIn("--resume", first)
        self.assertEqual(first[first.index("--tools") + 1], "")
        later = runner.build_args(policy.BUILD, Path("m.json"), "sid", True, "opus")
        self.assertEqual(later[later.index("--resume") + 1], "sid")
        self.assertEqual(later[later.index("--model") + 1], "opus")
        # Inline, with room to grow. Each playbook costs a line of the index.
        self.assertLess(len(subprocess.list2cmdline(first)), runner.COMMAND_LIMIT - 500)
        self.assertIn("--system-prompt", first)
        teach = runner.build_args(policy.TEACH, Path("m.json"), "sid", False)
        self.assertEqual(teach[teach.index("--allowedTools") + 1],
                         first[first.index("--allowedTools") + 1])
        self.assertLess(len(subprocess.list2cmdline(teach)), runner.COMMAND_LIMIT - 500)

    def test_a_long_prompt_goes_through_a_file(self):
        # The user's own tools and asset libraries are appended to the prompt
        # and can take it past what Windows accepts on a command line.
        extra = "## The user's asset libraries\n" + "- a rock\n" * 2000
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(runner, "PROMPTS_DIR", Path(folder)):
            args = runner.build_args(policy.BUILD, Path("m.json"), "sid", False,
                                     extra=extra)
            self.assertNotIn("--system-prompt", args)
            path = Path(args[args.index("--system-prompt-file") + 1])
            self.assertEqual(path.read_text(encoding="utf-8"),
                             runner.system_prompt("", extra, True, policy.BUILD))
            self.assertLess(len(" ".join(args)), 30000)
            # Old prompt files do not pile up.
            for number in range(30):
                runner.prompt_file(f"s{number}", "x")
            self.assertLessEqual(len(list(Path(folder).glob("*.md"))), 21)

    def test_clean_env(self):
        env = runner.clean_env({"PATH": "x", "PYTHONHOME": "y", "ClaudeCode": "1"})
        self.assertEqual(env, {"PATH": "x"})

    def test_parser_handles_split_chunks_and_events(self):
        lines = [
            {"type": "system", "subtype": "init", "session_id": "s", "tools": ["a"],
             "mcp_servers": [{"name": "houdini", "status": "connected"}]},
            {"type": "stream_event", "event": {"type": "content_block_delta",
             "delta": {"type": "text_delta", "text": "Hel"}}},
            {"type": "assistant", "message": {"content": [
                {"type": "text", "text": "Hello"},
                {"type": "tool_use", "id": "t1",
                 "name": "mcp__houdini__get_selection", "input": {}}]}},
            {"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "t1", "is_error": True,
                 "content": [{"type": "text", "text": "boom"}]}]}},
            {"type": "result", "subtype": "success", "is_error": False,
             "result": "Hello", "duration_ms": 1200, "num_turns": 2},
        ]
        data = ("\n".join(json.dumps(l) for l in lines) + "\nnot json\n").encode()
        parser = runner.StreamParser()
        events = parser.feed(data[:57]) + parser.feed(data[57:]) + parser.flush()
        self.assertEqual(
            [e["kind"] for e in events],
            ["init", "text_delta", "text", "tool_start", "tool_end", "result", "raw"])
        self.assertTrue(events[0]["mcp_ok"])
        self.assertEqual(events[3]["name"], "get_selection")
        self.assertEqual(events[4]["text"], "boom")
        self.assertFalse(events[5]["is_error"])

    def test_parser_flags_signed_out_cli(self):
        parser = runner.StreamParser()
        events = parser.feed(json.dumps({
            "type": "assistant", "message": {"model": "<synthetic>", "content": [
                {"type": "text", "text": "Failed to authenticate"}]}}).encode() + b"\n")
        self.assertEqual(events, [])
        events = parser.feed(json.dumps({
            "type": "result", "subtype": "success", "is_error": True,
            "result": "Failed to authenticate: OAuth session expired"}).encode() + b"\n")
        self.assertTrue(events[0]["is_error"] and events[0]["auth_error"])

    def test_parser_reports_the_gate_and_does_not_show_it_as_the_user(self):
        # Seen with the real CLI 2.1.295: the Stop hook's reason arrives as a
        # user event with a text block, then a system notification, then the
        # model's second reply, then the result.
        lines = [
            {"type": "assistant", "message": {"content": [
                {"type": "text", "text": "I did not run check_model."}]}},
            {"type": "user", "message": {"role": "user", "content": [
                {"type": "text", "text": "Stop hook feedback:\nRun check_model."}]}},
            {"type": "system", "subtype": "notification", "key": "stop-hook-error",
             "text": "Stop hook error occurred"},
            {"type": "assistant", "message": {"content": [
                {"type": "text", "text": "Measured."}]}},
            {"type": "result", "subtype": "success", "is_error": False,
             "result": "Measured.", "num_turns": 2},
        ]
        data = "\n".join(json.dumps(l) for l in lines).encode() + b"\n"
        events = runner.StreamParser().feed(data)
        self.assertEqual([e["kind"] for e in events],
                         ["text", "gate", "text", "result"])
        self.assertEqual(events[1]["text"], "Run check_model.")
        self.assertFalse(events[3]["is_error"])
        self.assertEqual(events[3]["text"], "Measured.")

    @unittest.skipUnless(runner.find_mcp_command(), "needs this folder's .venv")
    def test_a_build_turn_has_the_turn_gate_and_no_other_turn_does(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(runner, "WORK_DIR", Path(folder)):
            build = runner.build_args(policy.BUILD, Path("m.json"), "sid", False)
            settings = Path(build[build.index("--settings") + 1])
            hook = json.loads(settings.read_text(encoding="utf-8")
                              )["hooks"]["Stop"][0]["hooks"][0]
            self.assertEqual(hook["command"], runner.find_mcp_command()[0])
            self.assertEqual(hook["args"], [str(runner.TURN_GATE)])
            self.assertTrue(runner.TURN_GATE.exists())
            self.assertEqual(build[build.index("--setting-sources") + 1], "project")
            for mode in (policy.ASK, policy.TEACH):
                self.assertNotIn("--settings", runner.build_args(
                    mode, Path("m.json"), "sid", True, built=True))
            with mock.patch.object(runner, "find_mcp_command", return_value=None):
                self.assertNotIn("--settings", runner.build_args(
                    policy.BUILD, Path("m.json"), "sid", False))

    def test_clean_error(self):
        self.assertEqual(
            runner.clean_error("<tool_use_error>Error: No such tool available: "
                               "build_network</tool_use_error>"),
            "No such tool available: build_network")
        self.assertEqual(
            runner.clean_error("Error executing tool get_node_card: Node type "
                               "'x' not found in Sop.\nmore"),
            "Node type 'x' not found in Sop.")
        self.assertEqual(runner.clean_error("  \n"), "failed")

    def test_summarize_input(self):
        self.assertEqual(
            runner.summarize_input("build_network", {
                "parent_path": "/obj/a", "nodes": [1, 2], "dry_run": True}),
            "/obj/a (2 nodes) dry run")


class MarkdownTests(unittest.TestCase):
    def test_blocks(self):
        out = markdown.to_html(
            "# Title\n\ntext with `code_span` and **bold** and node_path_name\n\n"
            "- one\n  - nested\n- two\n\n1. first\n\n```vex\n@P.y += 1; // <b>\n```\n\n"
            "| a | b |\n|---|---|\n| 1 | 2 |", COLORS)
        self.assertIn("Title</p>", out)
        self.assertIn("code_span", out)
        self.assertIn("<b>bold</b>", out)
        self.assertIn("node_path_name", out)       # underscores are not italics
        self.assertEqual(out.count("<ul"), 2)
        self.assertEqual(out.count("</ul>"), 2)
        self.assertIn("<ol", out)
        self.assertIn("@P.y += 1; // &lt;b&gt;", out)  # code is escaped
        self.assertIn("<th", out)

    def test_emphasis_can_wrap_a_code_span(self):
        out = markdown.to_html("- **`steps`** (default 24) and `a*b*c`", COLORS)
        self.assertNotIn("**", out)
        self.assertRegex(out, r"<b><span[^>]*>&nbsp;steps&nbsp;</span></b>")
        self.assertIn("a*b*c", out)                # code is never emphasised

    def test_a_link_leads_only_where_it_says(self):
        """A quote in the address must not end it and start another one that
        opens a program (seen with file:///C:/Windows/System32/calc.exe)."""
        for bad in ("file:///C:/Windows/System32/calc.exe", "share:on",
                    "file://a-pc/share/docs.exe"):
            for text in (f'[Houdini docs](https://sidefx.com/"href="{bad})',
                         f"[Houdini docs](https://sidefx.com/'href='{bad})",
                         f"[Houdini docs]({bad})", f'<a href="{bad}">x</a>',
                         f"\x000\x00 [a](https://a/`b`\"href=\"{bad})"):
                out = markdown.to_html(text, COLORS)
                for address in re.findall(r'href="([^"]*)"', out):
                    self.assertTrue(address.startswith("https://"), out)
                self.assertNotIn(f'"{bad}', out)
        out = markdown.to_html('see [the "docs"](https://sidefx.com/docs?a=1&b=2)', COLORS)
        self.assertIn('<a href="https://sidefx.com/docs?a=1&amp;b=2">', out)

    def test_unfinished_stream_does_not_break(self):
        out = markdown.to_html("so `far and ```py\nprint(1", COLORS)
        self.assertIn("far", out)
        out = markdown.to_html("```py\nprint(1", COLORS)
        self.assertIn("print(1", out)


class CheckpointTests(unittest.TestCase):
    """Label lists are newest-first, as hou.undos.undoLabels() returns them."""

    def test_untouched_stack_is_undone_exactly(self):
        before = ["older", "oldest"]
        after = ["set parm", "create node"] + before
        self.assertEqual(checkpoint.plan_revert(before, after, list(after)), ("undo", 2))

    def test_later_edits_are_never_undone(self):
        before = ["older"]
        after = ["create node"] + before
        now = ["user moved a node"] + after
        self.assertEqual(checkpoint.plan_revert(before, after, now), ("delete", 0))

    def test_truncated_stack_falls_back(self):
        before = ["c", "b", "a"]
        after = ["new", "c", "b"]          # "a" fell off the memory limit
        self.assertEqual(checkpoint.plan_revert(before, after, list(after)), ("delete", 0))

    def test_no_change(self):
        self.assertEqual(checkpoint.plan_revert(["a"], ["a"], ["a"]), ("undo", 0))


class NotesAndInputTests(unittest.TestCase):
    def test_notes_are_appended_to_the_system_prompt(self):
        self.assertTrue(runner.system_prompt("").startswith(policy.SYSTEM_PROMPT))
        self.assertNotIn("<notes>", runner.system_prompt(""))
        prompt = runner.system_prompt("Use my Baby Erode node.")
        self.assertTrue(prompt.startswith(policy.SYSTEM_PROMPT))
        self.assertIn("<notes>\nUse my Baby Erode node.\n</notes>", prompt)

    def test_untouched_template_counts_as_no_notes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "notes.md"
            with mock.patch.object(runner, "NOTES_PATH", path):
                self.assertEqual(runner.read_notes(), "")
                path.write_text(runner.NOTES_TEMPLATE, encoding="utf-8")
                self.assertEqual(runner.read_notes(), "")
                path.write_text("x" * (runner.NOTES_LIMIT + 50), encoding="utf-8")
                self.assertTrue(runner.read_notes().endswith("(notes truncated)"))

    def test_stream_input_for_images(self):
        args = runner.build_args(policy.ASK, Path("m.json"), "sid", False,
                                 notes="n", stream_input=True)
        self.assertEqual(args[args.index("--input-format") + 1], "stream-json")
        self.assertIn("<notes>", args[args.index("--system-prompt") + 1])
        line = runner.user_message([{"type": "text", "text": "hi"}])
        self.assertTrue(line.endswith(b"\n"))
        message = json.loads(line)
        self.assertEqual(message["type"], "user")
        self.assertEqual(message["message"]["content"][0]["text"], "hi")

    def test_lost_session_is_flagged(self):
        events = runner.StreamParser().feed(json.dumps({
            "type": "result", "subtype": "error_during_execution", "is_error": True,
            "result": "No conversation found with session ID: abc"}).encode() + b"\n")
        self.assertTrue(events[0]["lost_session"])

    def test_a_hidden_tool_is_shown_as_the_tool_it_is(self):
        def start(name, given):
            return runner.StreamParser().feed(json.dumps({
                "type": "assistant", "message": {"content": [{
                    "type": "tool_use", "id": "t1", "name": name,
                    "input": given}]}}).encode() + b"\n")[0]

        through = start("mcp__houdini__use_tool", {
            "name": "mcp__houdini__create_take", "arguments": {"name": "wide"}})
        self.assertEqual((through["name"], through["input"]),
                         ("create_take", {"name": "wide"}))
        read = start("mcp__houdini__use_read_tool", {"name": "list_takes"})
        self.assertEqual((read["name"], read["input"]), ("list_takes", {}))
        plain = start("mcp__houdini__more_tools", {"search": "take"})
        self.assertEqual((plain["name"], plain["input"]),
                         ("more_tools", {"search": "take"}))


class HistoryTests(unittest.TestCase):
    def test_round_trip_and_cleanup(self):
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(history, "CHATS_DIR", Path(folder)):
                history.save({"id": "empty", "items": [{"kind": "note", "text": "x"}]})
                self.assertEqual(history.recent(), [])     # nothing was said
                items = [
                    {"kind": "user", "text": "Build  a\nstaircase " + "x" * 80},
                    {"kind": "assistant", "text": "ok", "html": "<p>ok</p>"},
                    {"kind": "tool", "name": "build_network", "state": "running"},
                    {"kind": "revert", "id": 3, "state": "available", "text": "2 new nodes"},
                ]
                history.save({"id": "a", "session_id": "sid", "session_live": True,
                              "mode": "build", "hip": "shot.hip", "items": items})
                record = history.load("a")
                listed = history.recent()
                restored = history.latest_to_restore()
        self.assertEqual(items[1]["html"], "<p>ok</p>")      # caller's list untouched
        self.assertNotIn("html", record["items"][1])
        self.assertTrue(record["items"][1]["final"])
        self.assertEqual(record["items"][2]["state"], "stopped")
        self.assertEqual(record["items"][3]["state"], "expired")
        self.assertEqual(record["session_id"], "sid")
        self.assertEqual(len(listed), 1)
        self.assertTrue(listed[0]["title"].startswith("Build a staircase"))
        self.assertLessEqual(len(listed[0]["title"]), 60)
        self.assertEqual(restored["id"], "a")
        self.assertIsNone(history.load("missing"))


class MotionTests(unittest.TestCase):
    def test_prompts_become_one_sentence_each(self):
        self.assertEqual(motion.clean_prompt("  walk  forward. then stop. "),
                         "walk forward, then stop.")
        self.assertEqual(motion.clean_prompt(" . "), "")

    def test_validate(self):
        self.assertEqual(motion.validate([("walk", 4.0)]), "")
        self.assertIn("at least one", motion.validate([("", 4.0)]))
        self.assertIn("Every segment", motion.validate([("walk", 4.0), (" ", 2.0)]))
        self.assertIn("between", motion.validate([("walk", 12.0)]))

    def test_args_match_the_kimodo_cli(self):
        args = motion.build_args(
            [("walk forward", 5.0), ("stop. look left", 2.5)], Path("out/clip"), 7, 50)
        self.assertEqual(args[0], "walk forward. stop, look left.")
        self.assertEqual(args[args.index("--duration") + 1], "5 2.5")
        self.assertEqual(args[args.index("--seed") + 1], "7")
        self.assertEqual(args[args.index("--diffusion_steps") + 1], "50")
        self.assertIn("--bvh", args)
        self.assertEqual(args[args.index("--model") + 1], "Kimodo-SOMA-RP-v1.2")

    def test_text_encoder_stays_off_the_gpu(self):
        env = motion.generator_env("1")
        self.assertEqual(env["TEXT_ENCODER_DEVICE"], "cpu")
        self.assertEqual(env["CUDA_VISIBLE_DEVICES"], "1")
        self.assertNotIn("CUDA_VISIBLE_DEVICES", motion.generator_env(""))

    def test_reads_a_bvh_written_by_the_stand_in(self):
        with tempfile.TemporaryDirectory() as folder:
            stem = Path(folder) / "clip"
            subprocess.run(
                [sys.executable, str(ROOT / "tests" / "fake_kimodo.py"),
                 "walk. stop.", "--duration", "2 1.5", "--bvh", "--output", str(stem)],
                check=True, capture_output=True,
                env={**os.environ, "FAKE_KIMODO_DELAY": "0"})
            bvh = motion.find_bvh(Path(folder))
            info = motion.bvh_info(bvh)
        self.assertEqual(bvh.name, "clip.bvh")
        self.assertEqual(info["joints"], 16)
        self.assertEqual(info["frames"], 105)
        self.assertEqual(info["fps"], 30.0)
        self.assertEqual(info["seconds"], 3.5)
        self.assertEqual(info["height"], 173.0)       # toe end sites to head
        self.assertEqual(motion.suggest_scale(info["height"]), 0.01)
        self.assertEqual(motion.suggest_scale(1.78), 1.0)

    def test_static_root_is_detected(self):
        kimodo_like = (
            "HIERARCHY\nROOT Root\n{\n  OFFSET 0.0 0.0 0.0\n"
            "  CHANNELS 6 Xposition Yposition Zposition Zrotation Yrotation Xrotation\n"
            "  JOINT Hips\n  {\n    OFFSET 0.0 100.0 0.0\n"
            "    CHANNELS 6 Xposition Yposition Zposition Zrotation Yrotation Xrotation\n"
            "    JOINT Spine\n    {\n      OFFSET 0 20 0\n      CHANNELS 3 Zrotation Yrotation Xrotation\n"
            "      End Site\n      {\n        OFFSET 0 10 0\n      }\n    }\n  }\n}\n"
            "MOTION\nFrames: 2\nFrame Time: 0.033333\n")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "clip.bvh"
            path.write_text(kimodo_like, encoding="utf-8")
            info = motion.bvh_info(path)
            # Root carries the motion itself: nothing to drop.
            path.write_text(kimodo_like.replace(
                "    CHANNELS 6 Xposition Yposition Zposition Zrotation Yrotation Xrotation\n",
                "    CHANNELS 3 Zrotation Yrotation Xrotation\n"), encoding="utf-8")
            normal = motion.bvh_info(path)
        self.assertEqual(info["static_root"], "Root")
        self.assertEqual(info["joints"], 3)
        self.assertEqual(info["height"], 130.0)
        self.assertEqual(normal["static_root"], "")

    def test_failures_are_explained(self):
        self.assertEqual(
            motion.explain_failure("OSError: You are trying to access a gated repo", 1),
            motion.GATED_HINT)
        self.assertEqual(
            motion.explain_failure("ModuleNotFoundError: No module named 'kimodo'", 1),
            motion.NOT_INSTALLED)
        self.assertIn("exit code 3", motion.explain_failure("boom", 3))


class BridgeEndToEndTests(unittest.TestCase):
    """The real tool server, started exactly as the panel starts it,
    talking to a fake Houdini over the real RPC protocol."""

    @unittest.skipUnless(runner.find_mcp_command(), "needs this folder's .venv")
    def test_tool_call_reaches_houdini(self):
        server, port = fake_houdini.start()
        self.addCleanup(server.shutdown)
        command = runner.find_mcp_command()
        self.assertIsNotNone(command, "no .venv to run the tool server")
        config = json.loads(runner.write_mcp_config(port, command).read_text("utf-8"))
        spec = config["mcpServers"]["houdini"]
        proc = subprocess.Popen(
            [spec["command"], *spec["args"]],
            env={**runner.clean_env(dict(os.environ)), **spec["env"]},
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
        self.addCleanup(proc.terminate)

        def call(message):
            proc.stdin.write(json.dumps(message) + "\n")
            proc.stdin.flush()
            if "id" not in message:
                return None
            while True:
                line = proc.stdout.readline()
                self.assertTrue(line, "server exited")
                if line.strip():
                    return json.loads(line)

        call({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "test", "version": "0"}}})
        call({"jsonrpc": "2.0", "method": "notifications/initialized"})
        reply = call({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "get_node_info", "arguments": {"node_path": "/obj/geo1"}}})
        self.assertFalse(reply["result"].get("isError"), reply)
        payload = json.loads(reply["result"]["content"][0]["text"])
        self.assertEqual(payload["echo_params"]["node_path"], "/obj/geo1")
        self.assertEqual(len(fake_houdini.Handler.calls), 1)


def make_library(folder: Path) -> Path:
    """A two-scene library, indexed by the real tools/library/index.py."""
    small, big = "a" * 40, "b" * 40
    entry = {"kind": "scene", "ext": ".hip", "tier": 0, "topic": "Vex",
             "course": "Course A", "size": 1, "hdas": [], "path": ""}
    manifest = {"seen": {}, "files": {
        small: dict(entry, sha=small, src="Vex\\Course A\\connect.hip"),
        big: dict(entry, sha=big, src="Vex\\Course A\\city.hip")}}
    wrangle = ("int near[] = nearpoints(0, @P, ch('radius'));\n"
               "foreach (int pt; near) addprim(0, 'polyline', @ptnum, pt);")
    dumps = {
        small: {"saved": "19.5.368", "notes": [
            {"p": "/obj/geo1", "text": "Raise the radius slowly, the point count explodes"}],
            "nodes": [
                {"p": "/obj/geo1", "t": "Object/geo"},
                {"p": "/obj/geo1/scatter1", "t": "Sop/scatter::2.0", "parms": {"npts": "500"}},
                {"p": "/obj/geo1/wrangle1", "t": "Sop/attribwrangle",
                 "in": [[0, "/obj/geo1/scatter1"]], "code": {"snippet": wrangle}},
                {"p": "/obj/geo1/out", "t": "Sop/null", "f": "dr",
                 "in": [[0, "/obj/geo1/wrangle1"]]}]},
        big: {"saved": "20.0.1", "notes": [], "nodes": [{"p": "/obj/sim", "t": "Object/geo"}] + [
            {"p": f"/obj/sim/box{i}", "t": "Sop/box"} for i in range(100)]},
    }
    (folder / "dumps").mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    for sha, data in dumps.items():
        (folder / "dumps" / f"{sha}.json").write_text(json.dumps(data), encoding="utf-8")
    library_index.build(folder)
    return folder / "library.db"


class LibraryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.db = make_library(Path(cls.folder.name) / "library")
        cls.lib = library.Library(cls.db)

    @classmethod
    def tearDownClass(cls):
        cls.lib.db.close()
        cls.folder.cleanup()

    def test_code_search_finds_the_snippet_and_its_source(self):
        found = self.lib.search("nearpoints polyline")
        self.assertIn("addprim", found)
        self.assertIn("connect.hip", found)
        self.assertIn("Nothing in the library", self.lib.search("vellum"))
        self.assertIn("Give one or more words", self.lib.search("@ ()"))

    def test_partial_matches_are_returned_when_nothing_has_every_word(self):
        self.assertIn("addprim", self.lib.search("nearpoints vellum"))

    def test_note_search(self):
        self.assertIn("point count explodes", self.lib.search("radius explodes", "notes"))

    def test_scenes_are_found_by_node_types(self):
        found = self.lib.find_scenes(["scatter", "attribwrangle"])
        self.assertIn("aaaaaaaaaa", found)
        self.assertNotIn("bbbbbbbbbb", found)
        self.assertIn("No scene", self.lib.find_scenes(["vellumsolver"]))

    def test_small_scene_outline_shows_wiring_parms_and_code(self):
        outline = self.lib.scene("aaaaaaaaaa")
        self.assertIn("wrangle1 (Sop/attribwrangle) <- scatter1", outline)
        self.assertIn("npts = 500", outline)
        self.assertIn("nearpoints", outline)
        self.assertIn("No scene with id", self.lib.scene("cccccccccc"))

    def test_large_scene_gives_an_overview_then_a_branch(self):
        overview = self.lib.scene("bbbbbbbbbb")
        self.assertIn("Large scene", overview)
        self.assertIn("/obj/sim (Object/geo), 100 nodes: box x100", overview)
        self.assertNotIn("box42", overview)
        self.assertIn("box42 (Sop/box)", self.lib.scene("bbbbbbbbbb", "/obj/sim"))

    def test_node_usage(self):
        usage = self.lib.node_usage("scatter")
        self.assertIn("Sop/scatter::2.0", usage)
        self.assertIn("npts (1): 500 x1", usage)
        self.assertIn("scatter::2.0 -> attribwrangle -> null", self.lib.node_usage("attribwrangle"))
        self.assertIn("no node of type", self.lib.node_usage("pyrosolver"))

    @unittest.skipUnless(runner.find_mcp_command(), "needs this folder's .venv")
    def test_the_panel_offers_the_library_only_when_it_exists(self):
        without = runner.build_args(policy.ASK, Path("m.json"), "sid", False)
        # Playbooks are always offered; the user's own library only when indexed.
        self.assertNotIn("mcp__library__search_library", " ".join(without))
        self.assertNotIn("The user's library", " ".join(without))
        with mock.patch.object(runner, "LIBRARY_DB", self.db), \
                mock.patch.object(runner, "WORK_DIR", Path(self.folder.name)):
            self.assertIsNotNone(runner.find_library_command(), "no .venv with mcp")
            config = json.loads(runner.write_mcp_config(
                8123, runner.find_mcp_command()).read_text("utf-8"))
            self.assertEqual(sorted(config["mcpServers"]), ["houdini", "library"])
            for mode in (policy.ASK, policy.BUILD):
                args = runner.build_args(mode, Path("m.json"), "sid", False)
                allowed = args[args.index("--allowedTools") + 1].split(",")
                for name in policy.LIBRARY_TOOLS:
                    self.assertIn(f"mcp__library__{name}", allowed)
                self.assertIn("The user's library", runner.prompt_of(args))
            ask = runner.build_args(policy.ASK, Path("m.json"), "sid", False)
            self.assertNotIn("mcp__houdini__create_node",
                             ask[ask.index("--allowedTools") + 1].split(","))

    @unittest.skipUnless(runner.find_mcp_command(), "needs this folder's .venv")
    def test_the_server_answers_over_mcp(self):
        with mock.patch.object(runner, "LIBRARY_DB", self.db):
            command = runner.find_library_command()
        proc = subprocess.Popen(
            command, env={**runner.clean_env(dict(os.environ)),
                          "HOUDINI_COPILOT_LIBRARY": str(self.db)},
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
        self.addCleanup(proc.wait)
        self.addCleanup(proc.terminate)

        def call(message):
            proc.stdin.write(json.dumps(message) + "\n")
            proc.stdin.flush()
            if "id" not in message:
                return None
            while True:
                line = proc.stdout.readline()
                self.assertTrue(line, "server exited")
                if line.strip():
                    return json.loads(line)

        call({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "test", "version": "0"}}})
        call({"jsonrpc": "2.0", "method": "notifications/initialized"})
        listed = call({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        self.assertEqual(sorted(t["name"] for t in listed["result"]["tools"]),
                         sorted(policy.LIBRARY_TOOLS + (policy.PLAYBOOK_TOOL,)))
        reply = call({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
            "name": "search_library", "arguments": {"query": "nearpoints"}}})
        self.assertFalse(reply["result"].get("isError"), reply)
        self.assertIn("addprim", reply["result"]["content"][0]["text"])
        proc.stdin.close()
        proc.stdout.close()


if __name__ == "__main__":
    unittest.main()
